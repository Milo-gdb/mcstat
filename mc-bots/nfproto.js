// Utilitaires protocole NeoForge 1.21.1 (network negotiation)
'use strict';

function varint(v) {
  const parts = [];
  while (true) {
    const b = v & 0x7f;
    v >>>= 7;
    if (v) parts.push(b | 0x80);
    else { parts.push(b); break; }
  }
  return Buffer.from(parts);
}

function readVarint(buf, off = 0) {
  let n = 0, shift = 0, i = off;
  while (true) {
    const b = buf[i++];
    n |= (b & 0x7f) << shift;
    shift += 7;
    if (!(b & 0x80)) break;
  }
  return [n, i];
}

function mcString(s) {
  const b = Buffer.from(s, 'utf8');
  return Buffer.concat([varint(b.length), b]);
}

function readString(buf, off) {
  const [len, i] = readVarint(buf, off);
  return [buf.toString('utf8', i, i + len), i + len];
}

// --- Parseur NBT réseau (sans nom racine) : type byte + contenu ---
function readNbt(buf, off = 0) {
  function readPayload(type, o) {
    switch (type) {
      case 1: return [buf.readInt8(o), o + 1];
      case 2: return [buf.readInt16BE(o), o + 2];
      case 3: return [buf.readInt32BE(o), o + 4];
      case 4: return [Number(buf.readBigInt64BE(o)), o + 8];
      case 5: return [buf.readFloatBE(o), o + 4];
      case 6: return [buf.readDoubleBE(o), o + 8];
      case 7: { const len = buf.readInt32BE(o); o += 4; return [Array.from(buf.subarray(o, o + len)), o + len]; }
      case 8: { const len = buf.readUInt16BE(o); o += 2; return [buf.toString('utf8', o, o + len), o + len]; }
      case 9: {
        const elemType = buf.readUInt8(o); o += 1;
        const count = buf.readInt32BE(o); o += 4;
        const arr = [];
        for (let k = 0; k < count; k++) {
          const [v, no] = readPayload(elemType, o);
          arr.push(v); o = no;
        }
        return [arr, o];
      }
      case 10: {
        const obj = {};
        while (true) {
          const t = buf.readUInt8(o); o += 1;
          if (t === 0) break;
          const nameLen = buf.readUInt16BE(o); o += 2;
          const name = buf.toString('utf8', o, o + nameLen); o += nameLen;
          const [v, no] = readPayload(t, o);
          obj[name] = v; o = no;
        }
        return [obj, o];
      }
      case 11: { const len = buf.readInt32BE(o); o += 4 + len * 4; return [[], o]; }
      case 12: { const len = buf.readInt32BE(o); o += 4 + len * 8; return [[], o]; }
      default: throw new Error('NBT type inconnu ' + type + ' @' + o);
    }
  }
  const type = buf.readUInt8(off);
  return readPayload(type, off + 1);
}

// --- ModdedNetworkQueryPayload : map<protocol, set<component>> ---
// component : string id, string version, optional flow (bool + varint), bool optional
function buildQueryResponse(channels) {
  // channels : array de {id, version, flow (null|0|1), optional}
  // on déclare sur PLAY (1) et CONFIGURATION (4) ; optional=true => les canaux en trop sont ignorés
  const parts = [varint(2)];
  for (const proto of [1, 4]) {
    parts.push(varint(proto), varint(channels.length));
    for (const c of channels) {
      parts.push(mcString(c.id), mcString(c.version || ''));
      if (c.flow === null || c.flow === undefined) parts.push(Buffer.from([0]));
      else parts.push(Buffer.from([1]), varint(c.flow));
      parts.push(Buffer.from([c.optional === false ? 0 : 1]));
    }
  }
  return Buffer.concat(parts);
}

// --- ModdedNetworkSetupFailedPayload : map<ResourceLocation, Component NBT> ---
function parseSetupFailed(data) {
  const out = [];
  let [count, off] = readVarint(data, 0);
  for (let i = 0; i < count; i++) {
    let id;
    [id, off] = readString(data, off);
    let comp;
    [comp, off] = readNbt(data, off);
    out.push({ id, comp });
  }
  return out;
}

// Texte d'un Component ou argument : string directe, {"": "..."}, {text: ...}, {translate: ...}
function textOf(a) {
  if (a === null || a === undefined) return '';
  if (typeof a === 'string') return a;
  if (typeof a === 'object') {
    if (a[''] !== undefined) return String(a['']);
    if (a.text !== undefined) return String(a.text);
    if (a.translate !== undefined) return String(a.translate);
  }
  return String(a);
}

// Extrait {translate, args} d'un Component NBT ; déplie les components "failure.mod" nestés
function componentInfo(comp) {
  if (typeof comp === 'string') return { translate: comp, args: [] };
  const translate = comp.translate || '';
  const withArgs = (comp.with || []).map(textOf);
  if (translate.endsWith('failure.mod')) {
    const nested = (comp.with || [])[1];
    if (nested && typeof nested === 'object') {
      const inner = componentInfo(nested);
      return { ...inner, mod: withArgs[0] };
    }
  }
  return { translate, args: withArgs, fallback: comp.fallback };
}

module.exports = { varint, readVarint, mcString, readString, readNbt, buildQueryResponse, parseSetupFailed, componentInfo };
