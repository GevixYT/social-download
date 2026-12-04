/* Offline contract tests for the MV3 relay; no browser profile is touched. */
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function event() {
  const listeners = [];
  return { addListener(fn) { listeners.push(fn); }, emit(...args) { return Promise.all(listeners.map(fn => fn(...args))); } };
}

function port(name) {
  return {
    name, sent: [], onMessage: event(), onDisconnect: event(),
    postMessage(message) { this.sent.push(message); },
  };
}

function environment() {
  const native = port('native');
  const timers = new Map();
  let nextTimer = 0;
  let connections = 0;
  let stored = {};
  const menus = [];
  const chrome = {
    runtime: {
      getURL: file => `chrome-extension://example/${file}`,
      connectNative(name) { assert.equal(name, 'com.gevix.yt_local'); connections++; return native; },
      onConnect: event(), onInstalled: event(),
    },
    action: { onClicked: event() },
    contextMenus: { onClicked: event(), removeAll(fn) { fn(); }, create(menu) { menus.push(menu); } },
    storage: { session: { async get() { return stored; }, async set(value) { stored = { ...stored, ...value }; } } },
    tabs: { async query() { return []; }, async create() {}, async update() {} },
    windows: { async update() {} },
  };
  const context = vm.createContext({
    chrome, URL, console,
    importScripts(...files) { for (const file of files) runExtensionScript(file); },
    setTimeout(fn) { const id = ++nextTimer; timers.set(id, fn); return id; },
    clearTimeout(id) { timers.delete(id); },
  });
  function runExtensionScript(file) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../extension', file), 'utf8'), context);
  }
  runExtensionScript('background.js');
  return { chrome, native, timers, menus, get source() { return stored.source; }, get connections() { return connections; } };
}

test('same request IDs from two dashboard pages cannot cross replies', async () => {
  const env = environment();
  const first = port('yt-local-ui');
  const second = port('yt-local-ui');
  await env.chrome.runtime.onConnect.emit(first);
  await env.chrome.runtime.onConnect.emit(second);
  await first.onMessage.emit({ id: '1', action: 'hello', payload: {} });
  await second.onMessage.emit({ id: '1', action: 'hello', payload: {} });
  assert.equal(env.connections, 1);
  assert.equal(env.native.sent.length, 2);
  assert.notEqual(env.native.sent[0].id, env.native.sent[1].id);
  await env.native.onMessage.emit({ id: env.native.sent[1].id, ok: true, result: { owner: 'second' } });
  await env.native.onMessage.emit({ id: env.native.sent[0].id, ok: true, result: { owner: 'first' } });
  assert.equal(first.sent.at(-1).result.owner, 'first');
  assert.equal(second.sent.at(-1).result.owner, 'second');
  assert.equal(first.sent.at(-1).id, '1');
  assert.equal(env.timers.size, 0);
});

test('closing dashboard does not tear down native download connection', async () => {
  const env = environment();
  const first = port('yt-local-ui');
  const second = port('yt-local-ui');
  await env.chrome.runtime.onConnect.emit(first);
  await env.chrome.runtime.onConnect.emit(second);
  await first.onMessage.emit({ id: '1', action: 'enqueue', payload: { url: 'https://youtu.be/BaW_jenozKc' } });
  await first.onDisconnect.emit();
  assert.equal(env.timers.size, 0);
  const count = first.sent.length;
  await env.native.onMessage.emit({ event: 'job', data: { id: 'job', status: 'running' } });
  assert.equal(first.sent.length, count);
  assert.equal(second.sent.at(-1).event, 'job');
  assert.equal(env.connections, 1);
});

test('unsupported actions never reach the native host', async () => {
  const env = environment();
  const client = port('yt-local-ui');
  await env.chrome.runtime.onConnect.emit(client);
  await client.onMessage.emit({ id: '1', action: 'exec', payload: { command: 'calc' } });
  assert.equal(env.connections, 0);
  assert.equal(client.sent.at(-1).ok, false);
});

test('analysis cancellation preserves its correlation ID and the original request', async () => {
  const env = environment();
  const client = port('yt-local-ui');
  await env.chrome.runtime.onConnect.emit(client);
  const analysisId = 'a'.repeat(32);
  await client.onMessage.emit({ id: 'check', action: 'analyze', payload: { analysis_id: analysisId } });
  await client.onMessage.emit({ id: 'stop', action: 'cancel_analysis', payload: { analysis_id: analysisId } });
  assert.equal(env.native.sent[1].action, 'cancel_analysis');
  assert.equal(env.native.sent[1].payload.analysis_id, analysisId);
  await env.native.onMessage.emit({ id: env.native.sent[1].id, ok: true, result: { cancelled: true } });
  await env.native.onMessage.emit({ id: env.native.sent[0].id, ok: false, error: 'Analysis cancelled.' });
  assert.equal(client.sent.find(message => message.id === 'stop').ok, true);
  assert.equal(client.sent.find(message => message.id === 'check').error, 'Analysis cancelled.');
  assert.equal(env.timers.size, 0);
});

test('missing native host rejects pending requests with installation guidance', async () => {
  const env = environment();
  const client = port('yt-local-ui');
  await env.chrome.runtime.onConnect.emit(client);
  await client.onMessage.emit({ id: '1', action: 'hello', payload: {} });
  env.chrome.runtime.lastError = { message: 'Specified native messaging host not found.' };
  await env.native.onDisconnect.emit();
  const response = client.sent.find(message => message.id === '1');
  assert.equal(response.ok, false);
  assert.match(response.error, /install\.cmd/);
  assert.equal(env.timers.size, 0);
  assert.equal(client.sent.at(-1).event, 'disconnected');
});

test('unknown UI port is ignored and request timeout is bounded', async () => {
  const env = environment();
  const unknown = port('other-extension');
  await env.chrome.runtime.onConnect.emit(unknown);
  await unknown.onMessage.emit({ id: '1', action: 'hello' });
  assert.equal(env.connections, 0);
  const client = port('yt-local-ui');
  await env.chrome.runtime.onConnect.emit(client);
  await client.onMessage.emit({ id: 'timeout', action: 'hello' });
  for (const callback of env.timers.values()) callback();
  const response = client.sent.find(message => message.id === 'timeout');
  assert.equal(response.ok, false);
  assert.match(response.error, /timed out/);
});

test('toolbar and context menu capture only supported media links', async () => {
  const env = environment();
  await env.chrome.runtime.onInstalled.emit();
  assert.equal(env.menus.length, 2);
  assert.ok(env.menus.every(menu => menu.title === 'Download with Social Download'));
  assert.ok(env.menus[0].targetUrlPatterns.includes('*://www.instagram.com/reel/*'));
  assert.ok(env.menus[0].targetUrlPatterns.includes('*://vt.tiktok.com/*'));
  assert.ok(env.menus[0].targetUrlPatterns.includes('*://player.vimeo.com/video/*'));
  assert.ok(env.menus[0].targetUrlPatterns.includes('*://old.reddit.com/r/*/comments/*'));
  assert.ok(env.menus[0].targetUrlPatterns.includes('*://mobile.twitter.com/*/status/*'));
  for (const url of [
    'https://www.youtu.be/BaW_jenozKc',
    'https://m.instagram.com/someone/reels/Cx_abc/',
    'https://www.instagram.com/share/p/_code/',
    'https://www.tiktok.com/@a-b/photo/123456',
    'https://www.tiktok.com/@/video/123456',
    'https://www.tiktok.com/t/Z_somecode/',
    'https://vm.tiktok.com/Ab_cd/',
    'https://vimeo.com/123456789/abcdef1234',
    'https://player.vimeo.com/video/123456789?h=abcdef1234&autoplay=1',
    'https://vimeo.com/channels/staff-picks/123456789/',
    'https://vimeo.com/groups/test/videos/123456789',
    'https://vimeo.com/showcase/654/video/123456789',
    'https://old.reddit.com/r/animals/comments/1abc2d/a_short_video/?utm_source=share',
    'https://www.reddit.com/comments/1abc2d/a_short_video/',
    'https://www.reddit.com/r/animals/s/AbCd_123',
    'https://redd.it/1abc2d',
    'https://v.redd.it/aabbcc123',
    'https://x.com/account/status/1234567890123456789/video/1',
    'https://m.twitter.com/i/status/1234567890123456789',
    'https://mobile.x.com/i/web/status/1234567890123456789/photo/2',
  ]) {
    await env.chrome.action.onClicked.emit({ url });
    assert.equal(env.source.url, url);
  }
  const allowed = env.source.url;
  for (const url of [
    'https://www.instagram.com/someone/',
    'https://www.tiktok.com/@someone',
    'https://www.youtube.com/channel/sample',
    'https://user@www.instagram.com/p/code/',
    'https://www.instagram.com.evil.test/p/code/',
    'https://www.tiktok.com:8080/@someone/video/123',
    'https://vimeo.com/staffpicks',
    'https://vimeo.com/123456789/invalid_hash/',
    'https://player.vimeo.com/video/123456789?h=invalid_hash',
    'https://player.vimeo.com.evil.test/video/123456789?h=abcdef1234',
    'https://www.reddit.com/r/animals/',
    'https://www.reddit.com/r/animals/comments/1abc2d/a_short_video/1def2a',
    'https://user@www.reddit.com/comments/1abc2d/a_short_video/',
    'https://x.com/account',
    'https://x.com/account/status/123456789/video/0',
    'https://twitter.com.evil.test/account/status/123456789/video/1',
  ]) {
    await env.chrome.action.onClicked.emit({ url });
    assert.equal(env.source.url, allowed);
  }
  const contextLink = 'https://www.tiktok.com/@some.one/video/123456';
  await env.chrome.contextMenus.onClicked.emit({ menuItemId: 'yt-local-link', linkUrl: contextLink });
  assert.equal(env.source.url, contextLink);
});
