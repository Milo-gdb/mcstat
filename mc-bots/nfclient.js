// Handler NeoForge 1.21.1 pour bots Mineflayer : negotiation + configuration
'use strict';
const fs = require('fs');
const path = require('path');
const { buildQueryResponse, readVarint, readString, varint, mcString } = require('./nfproto');

function loadChannels() {
  const file = path.join(__dirname, 'channels.json');
  if (!fs.existsSync(file)) throw new Error('channels.json manquant : lancer learn2.js d\'abord');
  const channels = JSON.parse(fs.readFileSync(file, 'utf8'));
  return Object.entries(channels).map(([id, c]) => ({ id, version: c.version, flow: c.flow, optional: true }));
}

// canaux internes NeoForge (registrations optional, version "1") declares par le vrai client
// flow : 0 = SERVERBOUND, 1 = CLIENTBOUND, null = bidirectionnel
const NF_CHANNELS = [
  { id: 'neoforge:config_file', version: '1', flow: 1, optional: true },
  { id: 'neoforge:frozen_registry_sync_start', version: '1', flow: 1, optional: true },
  { id: 'neoforge:frozen_registry', version: '1', flow: 1, optional: true },
  { id: 'neoforge:frozen_registry_sync_completed', version: '1', flow: null, optional: true },
  { id: 'neoforge:known_registry_data_maps', version: '1', flow: 1, optional: true },
  { id: 'neoforge:known_registry_data_maps_reply', version: '1', flow: 0, optional: true },
  { id: 'neoforge:extensible_enum_data', version: '1', flow: 1, optional: true },
  { id: 'neoforge:extensible_enum_ack', version: '1', flow: 0, optional: true },
  { id: 'neoforge:feature_flags', version: '1', flow: 1, optional: true },
  { id: 'neoforge:feature_flags_ack', version: '1', flow: 0, optional: true },
  { id: 'neoforge:advanced_add_entity', version: '1', flow: 1, optional: true },
  { id: 'neoforge:advanced_open_screen', version: '1', flow: 1, optional: true },
  { id: 'neoforge:auxiliary_light_data', version: '1', flow: 1, optional: true },
  { id: 'neoforge:registry_data_map_sync', version: '1', flow: 1, optional: true },
  { id: 'neoforge:advanced_container_set_data', version: '1', flow: 1, optional: true },
  { id: 'neoforge:custom_time_packet', version: '1', flow: 1, optional: true },
  { id: 'neoforge:sync_attachments', version: '1', flow: 1, optional: true },
];

// canaux optionnels des mods (extraits du bytecode des jars) : declares en minecraft:register
// pour les rendre ad-hoc cote serveur -> les mods peuvent envoyer leurs payloads non-negocies
function loadExtraChannels() {
  const file = path.join(__dirname, 'extra_channels.json');
  if (!fs.existsSync(file)) return [];
  return JSON.parse(fs.readFileSync(file, 'utf8'));
}

// canaux confirmes comme vrais payloads (ldc->type() dans le bytecode) : envoyes EN PREMIER
function loadPriorityChannels() {
  const file = path.join(__dirname, 'priority_channels.json');
  if (!fs.existsSync(file)) return [];
  return JSON.parse(fs.readFileSync(file, 'utf8'));
}

// envoie minecraft:register en paquets <20KB espaces (la limite serverbound ~32KB, le spam coupe la connexion)
function sendRegisterChunks(send, ids, log) {
  const MAX = 20000, DELAY = 150;
  const chunks = [];
  let chunk = [], size = 0;
  for (const id of ids) {
    if (size + id.length + 1 > MAX && chunk.length) { chunks.push(chunk); chunk = []; size = 0; }
    chunk.push(id); size += id.length + 1;
  }
  if (chunk.length) chunks.push(chunk);
  let i = 0;
  const next = () => {
    if (i >= chunks.length) { log('minecraft:register termine (' + ids.length + ' canaux, ' + chunks.length + ' paquets)'); return; }
    send('minecraft:register', Buffer.from(chunks[i].join('\0'), 'utf8'));
    i++;
    setTimeout(next, DELAY);
  };
  next();
}

// parse known_registry_data_maps : map<registryKey, list<{id, mandatory}>>
function parseKnownDataMaps(data) {
  const out = [];
  let [count, off] = readVarint(data, 0);
  for (let i = 0; i < count; i++) {
    let key;
    [key, off] = readString(data, off);
    let n;
    [n, off] = readVarint(data, off);
    const ids = [];
    for (let j = 0; j < n; j++) {
      let id;
      [id, off] = readString(data, off);
      off += 1; // bool mandatory
      ids.push(id);
    }
    out.push({ key, ids });
  }
  return out;
}

function buildKnownDataMapsReply(entries) {
  const parts = [varint(entries.length)];
  for (const e of entries) {
    parts.push(mcString(e.key), varint(e.ids.length));
    for (const id of e.ids) parts.push(mcString(id));
  }
  return Buffer.concat(parts);
}

function attach(bot, opts = {}) {
  const verbose = opts.verbose || false;
  const log = (...a) => { if (verbose) console.log('[nf]', ...a); };
  const send = (channel, data) => bot._client.write('custom_payload', { channel, data: data || Buffer.alloc(0) });
  const channels = loadChannels();
  let negotiated = false;
  let settingsSent = false;

  // le vrai client envoie client_information (settings) en debut de configuration ;
  // mineflayer ne le fait qu'au login play -> trop tard (createCookie NPE -> invalid_player_data)
  bot._client.on('state', (state) => {
    if (state === 'configuration' && !settingsSent) {
      settingsSent = true;
      bot._client.write('settings', {
        locale: bot.settings?.locale || 'en_US',
        viewDistance: bot.settings?.viewDistance === 'far' ? 12 : 10,
        chatFlags: 0,
        chatColors: true,
        skinParts: 0x7f,
        mainHand: 1,
        enableTextFiltering: false,
        enableServerListing: true,
        particleStatus: 0,
      });
      log('settings (client_information) envoye');
    }
  });

  bot._client.on('packet', (data, meta) => {
    // NB : pong et finish_configuration sont deja geres par mineflayer/minecraft-protocol
    if (meta.state === 'configuration' && meta.name !== 'custom_payload' && meta.name !== 'keep_alive') {
      log('pkt config:', meta.name);
    }
    if (meta.name !== 'custom_payload') return;
    const ch = data.channel;
    if (meta.state === 'configuration') {
      switch (ch) {
        case 'neoforge:register':
          if (!negotiated) {
            send('neoforge:register', buildQueryResponse([...channels, ...NF_CHANNELS]));
            log('query repondu avec', channels.length + NF_CHANNELS.length, 'canaux');
          }
          break;
        case 'c:version':
          send('c:version', data.data || Buffer.from([1, 1])); // reponse miroir
          log('c:version repondu');
          break;
        case 'c:register': {
          const ids = ['c:version', 'c:register', 'c:unregister', ...channels.map((c) => c.id)];
          send('c:register', Buffer.concat([
            varint(1), mcString('play'),
            varint(ids.length), ...ids.map(mcString),
          ]));
          log('c:register repondu');
          break;
        }
        case 'neoforge:network': {
          negotiated = true;
          log('negociation OK');
          // comme le vrai client NeoForge : annoncer les canaux ecoutes (format dinnerbone, separes par \0)
          const base = ['minecraft:brand', 'minecraft:register', 'minecraft:unregister', 'neoforge:register',
            ...channels.map((c) => c.id),
            ...NF_CHANNELS.filter((c) => c.flow === 1 || c.flow === null).map((c) => c.id),
            ...loadPriorityChannels()]; // les critiques en premier (paquet 1)
          const listening = [...new Set([...base, ...loadExtraChannels()])];
          sendRegisterChunks(send, listening, log);
          break;
        }
        case 'neoforge:feature_flags':
          send('neoforge:feature_flags_ack');
          log('feature_flags ack');
          break;
        case 'neoforge:extensible_enum_data':
          send('neoforge:extensible_enum_ack');
          log('extensible_enum ack');
          break;
        case 'neoforge:known_registry_data_maps': {
          const entries = parseKnownDataMaps(data.data);
          send('neoforge:known_registry_data_maps_reply', buildKnownDataMapsReply(entries));
          log('known_data_maps reply (' + entries.length + ' registries)');
          break;
        }
        case 'neoforge:frozen_registry_sync_completed':
          send('neoforge:frozen_registry_sync_completed');
          log('frozen registry sync ack');
          break;
        default:
          log('payload config ignore:', ch, data.data ? data.data.length : 0);
      }
    } else if (verbose) {
      log('payload play:', ch);
    }
  });
}

module.exports = { attach };
