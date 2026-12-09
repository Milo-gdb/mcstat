// bot_daemon.js — bot mineflayer NeoForge pilote par mcstat via socket unix.
// Relaie le chat dans <name>.chat.jsonl ; obeit aux commandes JSON {cmd,text} sur <name>.sock.
'use strict';
const fs = require('fs');
const net = require('net');
const os = require('os');
const path = require('path');
const mc = require('mineflayer');
const nf = require('./nfclient');

const name = process.argv[2];
if (!name) { console.error('usage: node bot_daemon.js <pseudo>'); process.exit(2); }
const host = process.env.MC_HOST || '127.0.0.1';
const port = parseInt(process.env.MC_PORT || '25565', 10);
const botdir = process.env.MCSTAT_BOTDIR || path.join(os.homedir(), '.local/share/mcstat/bots');
fs.mkdirSync(botdir, { recursive: true });

const sockPath = path.join(botdir, name + '.sock');
const chatFile = path.join(botdir, name + '.chat.jsonl');
const statusFile = path.join(botdir, name + '.status.json');
try { fs.unlinkSync(sockPath); } catch (_) {}

function setStatus(state, extra) {
  fs.writeFileSync(statusFile, JSON.stringify({ name, state, pid: process.pid, ts: Date.now(), ...(extra || {}) }));
}
function logChat(kind, user, text) {
  fs.appendFileSync(chatFile, JSON.stringify({ ts: Date.now(), kind, user, text }) + '\n');
}
function cleanup() {
  try { fs.unlinkSync(sockPath); } catch (_) {}
  try { server.close(); } catch (_) {}
}
function chatText(c) {
  // reason de kick : string, JSON stringifié ou component chat -> texte lisible
  if (typeof c === 'string') { try { c = JSON.parse(c); } catch (_) { return c; } }
  if (!c || typeof c !== 'object') return String(c);
  return (c.text || c.translate || '') + (c.extra || c.with || []).map(chatText).join('');
}

setStatus('connecting');
const bot = mc.createBot({ host, port, username: name, version: '1.21.1', auth: 'offline', checkTimeoutInterval: 90000 });
nf.attach(bot);
// avale les erreurs de parsing des paquets moddes (non fatales)
bot._client.on('error', () => {});

const password = process.env.MC_BOT_PASSWORD || 'mcbot123';
let authed = false;
let lastAuth = 0;
let authRetry = null;
function tryAuth(cmd) {
  const now = Date.now();
  if (authed || now - lastAuth < 6000) return;
  lastAuth = now;
  bot.chat('/' + cmd + ' ' + password);
}
bot.on('spawn', () => setStatus('spawned'));
bot.on('chat', (user, text) => logChat('chat', user, text));
bot.on('whisper', (user, text) => logChat('whisper', user, text));
bot.on('message', (msg, pos) => {
  const text = msg.toString();
  if (text && pos !== 'chat') {
    logChat('system', null, text);
    if (/wait a moment before register/i.test(text)) {
      if (!authRetry) authRetry = setTimeout(() => { authRetry = null; tryAuth('register'); }, 12000);
      return;
    }
    if (/use \/register|\/register <pass/i.test(text)) { tryAuth('register'); return; }
    if (/authenticate|\/login/i.test(text)) { tryAuth('login'); return; }
    if (/successfully registered/i.test(text)) {
      authed = true;
      setStatus('spawned', { authed: 'registered' });
    } else if (/logged in|authenticated/i.test(text)) {
      authed = true;
      setStatus('spawned', { authed: 'login' });
    }
  }
});
bot.on('playerJoined', (p) => { if (p.username !== name) logChat('join', p.username, 'a rejoint'); });
bot.on('playerLeft', (p) => logChat('leave', p.username, 'a quitte'));
let lastErr = null;
let endState = 'offline';
bot.on('kicked', (reason) => {
  lastErr = chatText(reason).slice(0, 300);
  endState = 'kicked';
  setStatus('kicked', { reason: lastErr });
  logChat('system', null, 'KICKED: ' + lastErr);
});
bot.on('end', () => {
  try { setStatus(endState, lastErr ? { reason: lastErr } : {}); } catch (_) {}
  cleanup();
  process.exit(0);
});
bot.on('error', (e) => {
  if (!lastErr) { lastErr = e.message; endState = 'error'; }
  setStatus('error', { reason: e.message });
});

// socket de commande : une ligne JSON par ordre -> {"ok":true}\n
const server = net.createServer((conn) => {
  let buf = '';
  conn.on('data', (d) => {
    buf += d.toString('utf8');
    let idx;
    while ((idx = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, idx); buf = buf.slice(idx + 1);
      let cmd;
      try { cmd = JSON.parse(line); } catch { conn.write('{"ok":false,"err":"bad json"}\n'); continue; }
      try {
        if (cmd.cmd === 'chat') {
          bot.chat(String(cmd.text || '').slice(0, 256));
          conn.write('{"ok":true}\n');
        } else if (cmd.cmd === 'quit') {
          conn.write('{"ok":true}\n');
          conn.end(() => { try { bot.quit(); } catch (_) { bot._client.end(); } });
        } else if (cmd.cmd === 'status') {
          conn.write(JSON.stringify({ ok: true, spawned: bot.entity != null }) + '\n');
        } else {
          conn.write('{"ok":false,"err":"unknown cmd"}\n');
        }
      } catch (e) {
        try { conn.write(JSON.stringify({ ok: false, err: e.message }) + '\n'); } catch (_) {}
      }
    }
  });
});
server.listen(sockPath, () => fs.chmodSync(sockPath, 0o600));
process.on('SIGTERM', () => { try { bot.quit(); } catch (_) {} cleanup(); process.exit(0); });
process.on('SIGINT', () => { try { bot.quit(); } catch (_) {} cleanup(); process.exit(0); });
