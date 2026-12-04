/* Native Messaging is the only route to the local downloader. No HTTP listener. */
importScripts("sources.js");
const HOST = "com.gevix.yt_local";
const UI_URL = chrome.runtime.getURL("app.html");
const clients = new Set();
const pending = new Map();
let nativePort = null;
let nextId = 0;

function post(port, value) {
  try { port.postMessage(value); } catch { /* Page was closed. */ }
}

function broadcast(value) { for (const client of clients) post(client, value); }

function humanizeNativeError(message) {
  if (/not found|not registered|specified native messaging host|access.*forbidden/i.test(message)) {
    return "The local helper is missing or isn't authorized. Run install.cmd, then click Retry.";
  }
  return `The local helper disconnected. Click Retry. ${message || ""}`.trim();
}

function connectHost() {
  if (nativePort) return nativePort;
  const port = chrome.runtime.connectNative(HOST);
  nativePort = port;
  port.onMessage.addListener(message => {
    if (message.event) { broadcast(message); return; }
    const request = pending.get(message.id);
    if (!request) return;
    clearTimeout(request.timer);
    pending.delete(message.id);
    post(request.client, { ...message, id: request.clientId });
  });
  port.onDisconnect.addListener(() => {
    const reason = humanizeNativeError(chrome.runtime.lastError?.message || "");
    if (nativePort === port) nativePort = null;
    for (const [id, request] of pending) {
      clearTimeout(request.timer);
      post(request.client, { id: request.clientId, ok: false, error: reason });
      pending.delete(id);
    }
    broadcast({ event: "disconnected", error: reason });
  });
  return port;
}

async function sourceForPage() {
  const { source } = await chrome.storage.session.get("source");
  return source && parseMediaUrl(source.url) ? source : null;
}

chrome.runtime.onConnect.addListener(client => {
  if (client.name !== "yt-local-ui") return;
  clients.add(client);
  sourceForPage().then(source => { if (source) post(client, { event: "source", data: source, initial: true }); });
  client.onDisconnect.addListener(() => {
    clients.delete(client);
    for (const [id, request] of pending) {
      if (request.client !== client) continue;
      clearTimeout(request.timer);
      pending.delete(id);
    }
  });
  client.onMessage.addListener(async message => {
    if (!message || typeof message.id !== "string" || typeof message.action !== "string") return;
    if (message.action === "source") {
      post(client, { id: message.id, ok: true, result: await sourceForPage() });
      return;
    }
    const allowed = ["hello", "analyze", "cancel_analysis", "enqueue", "list", "cancel", "open_folder", "choose_folder", "choose_cookie_file", "settings"];
    if (!allowed.includes(message.action)) {
      post(client, { id: message.id, ok: false, error: "This action is unavailable." });
      return;
    }
    const id = `request-${++nextId}`;
    const timeout = ["analyze", "choose_folder", "choose_cookie_file"].includes(message.action) ? 240000 : 45000;
    const timer = setTimeout(() => {
      pending.delete(id);
      post(client, { id: message.id, ok: false, error: "The local helper timed out. Check your connection and try again." });
    }, timeout);
    pending.set(id, { client, clientId: message.id, timer });
    try { connectHost().postMessage({ id, action: message.action, payload: message.payload || {} }); }
    catch (error) {
      clearTimeout(timer);
      pending.delete(id);
      post(client, { id: message.id, ok: false, error: humanizeNativeError(error.message) });
    }
  });
});

async function showDashboard(source) {
  if (source && parseMediaUrl(source.url)) {
    await chrome.storage.session.set({ source });
    broadcast({ event: "source", data: source });
  }
  const tabs = await chrome.tabs.query({});
  const existing = tabs.find(tab => tab.url?.split("#")[0] === UI_URL);
  if (existing) {
    await chrome.tabs.update(existing.id, { active: true });
    if (existing.windowId) await chrome.windows.update(existing.windowId, { focused: true });
  } else await chrome.tabs.create({ url: UI_URL });
}

chrome.action.onClicked.addListener(tab => {
  showDashboard({ url: tab.url, title: tab.title || "" }).catch(console.error);
});

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: "yt-local-link", title: "Download with Social Download", contexts: ["link"],
      targetUrlPatterns: SOURCE_URL_PATTERNS
    });
    chrome.contextMenus.create({
      id: "yt-local-page", title: "Download with Social Download", contexts: ["page", "video"],
      documentUrlPatterns: SOURCE_URL_PATTERNS
    });
  });
});

chrome.contextMenus.onClicked.addListener(info => {
  const url = info.menuItemId === "yt-local-link" ? info.linkUrl : info.pageUrl;
  if (parseMediaUrl(url)) showDashboard({ url, title: "" }).catch(console.error);
});
