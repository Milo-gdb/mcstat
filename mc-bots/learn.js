// Apprentissage itératif de la négociation NeoForge du serveur Bat K SMP
'use strict';
const fs = require('fs');
const path = require('path');
const mineflayer = require('mineflayer');
const { buildQueryResponse, parseSetupFailed, componentInfo } = require('./nfproto');

const STATE_FILE = path.join(__dirname, 'channels.json');
const channels = fs.existsSync(STATE_FILE) ? JSON.parse(fs.readFileSync(STATE_FILE, 'utf8')) : {};
const save = () => fs.writeFileSync(STATE_FILE, JSON.stringify(channels, null, 1));

const MAX_ITER = 12;
let iteration = 0;
let learnedSomething = false;

function connectOnce() {
  iteration++;
  learnedSomething = false;
  console.log(`\n===== ITERATION ${iteration} (${Object.keys(channels).length} canaux connus) =====`);
  const bot = mineflayer.createBot({
    host: process.env.MC_HOST || '146.59.139.188',
    port: parseInt(process.env.MC_PORT || '25565', 10),
    username: 'TestBotDevin', auth: 'offline', version: '1.21.1',
    brand: 'neoforge',
  });
  let negotiated = false;
  let iterDone = false;

  bot._client.on('packet', (data, meta) => {
    if (meta.name !== 'custom_payload') return;
    const ch = data.channel;
    if (ch === 'neoforge:register' && meta.state === 'configuration' && !negotiated) {
      const list = Object.entries(channels).map(([id, c]) => ({ id, version: c.version, flow: c.flow, optional: true }));
      console.log('>>> query recue, reponse avec', list.length, 'canaux');
      bot._client.write('custom_payload', { channel: 'neoforge:register', data: buildQueryResponse(list) });
      return;
    }
    if (ch === 'neoforge:modded_network_setup_failed') {
      const failures = parseSetupFailed(data.data);
      console.log(`${failures.length} echecs :`);
      const byType = {};
      for (const f of failures) {
        const info = componentInfo(f.comp);
        const t = info.translate.replace('neoforge.network.negotiation.failure.', '');
        byType[t] = (byType[t] || 0) + 1;
        if (t === 'missing.server.client') {
          if (!channels[f.id]) { channels[f.id] = { version: '', flow: null }; learnedSomething = true; }
        } else if (t === 'flow.server.missing' || t === 'flow.server.mismatch') {
          const flowName = String(info.args[0] || '').toUpperCase();
          const flow = flowName.includes('SERVERBOUND') ? 1 : 0;
          if (channels[f.id] && channels[f.id].flow !== flow) { channels[f.id].flow = flow; learnedSomething = true; }
          if (iteration <= 2) console.log('  flow', f.id, '->', flowName);
        } else if (t === 'version.mismatch') {
          const serverVer = String(info.args[1]);
          if (channels[f.id] && channels[f.id].version !== serverVer) { channels[f.id].version = serverVer; learnedSomething = true; }
          console.log('  version', f.id, '->', serverVer);
        } else if (t === 'missing.client.server') {
          if (channels[f.id]) { delete channels[f.id]; learnedSomething = true; }
        } else if (iteration <= 2) {
          console.log('  ', t, f.id, JSON.stringify(info).slice(0, 150));
        }
      }
      console.log('types:', JSON.stringify(byType));
      save();
      return;
    }
    if (ch === 'neoforge:network') {
      negotiated = true;
      console.log('*** NEGOCIATION REUSSIE (ModdedNetworkPayload recu) ***');
      save();
      return;
    }
    if (negotiated) {
      console.log('POST-NEGO payload:', ch, 'len=', data.data ? data.data.length : 0, 'hex=', data.data ? data.data.toString('hex').slice(0, 80) : '');
    }
  });

  // log des autres paquets post-négo
  bot._client.on('packet', (data, meta) => {
    if (negotiated && meta.state === 'configuration' && meta.name !== 'custom_payload' && meta.name !== 'keep_alive') {
      console.log('POST-NEGO pkt:', meta.name);
    }
  });

  bot.once('spawn', () => {
    console.log('*** SPAWN REUSSI ***');
    bot.quit();
    process.exit(0);
  });
  bot.on('kicked', (r) => {
    if (iterDone) return;
    iterDone = true;
    const s = JSON.stringify(r);
    console.log('kick:', s.slice(0, 150));
    save();
    setTimeout(() => {
      if (iteration < MAX_ITER) connectOnce();
      else { console.log('fin des iterations'); process.exit(1); }
    }, 45000);
  });
  bot.on('error', (e) => console.log('err:', e.message));
  bot.on('end', () => {});

  // si rien reçu en 20s (port filtré), on abandonne cette itération et on retente plus tard
  setTimeout(() => {
    if (!iterDone && !negotiated) {
      iterDone = true;
      console.log('iteration muette (port filtré?), retry dans 60s');
      try { bot._client.end(); } catch {}
      if (iteration < MAX_ITER) setTimeout(connectOnce, 60000);
      else process.exit(1);
    }
  }, 20000);
}

connectOnce();
setTimeout(() => { console.log('timeout global'); save(); process.exit(2); }, 600000);
