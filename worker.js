"use strict";
// No content script, arbitrary JavaScript tool, remote code, or page-message commands.
let socket = null;
let ready = false;
let heartbeat = null;
let connecting = false;
let serial = Promise.resolve();

function httpURL(value) {
  const url = new URL(value);
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || /[\x00-\x20\x7f]/.test(value)) {
    throw new Error('Only HTTP(S) addresses without embedded credentials are supported.');
  }
  return url.href;
}

function numberID(value) {
  if (!Number.isInteger(value) || value < 0) throw new Error('Invalid Chrome ID.');
  return value;
}

function tabInfo(tab) {
  return {id: tab.id, window_id: tab.windowId, title: (tab.title || '').slice(0, 300),
    url: (tab.url || tab.pendingUrl || '').slice(0, 8192), active: Boolean(tab.active), pinned: Boolean(tab.pinned)};
}

async function normalTab(id) {
  const tab = await chrome.tabs.get(numberID(id));
  if (tab.incognito) throw new Error('Incognito tabs are not supported.');
  return tab;
}

async function selectedTab(id) {
  if (id !== undefined) return normalTab(id);
  const tabs = await chrome.tabs.query({active: true, lastFocusedWindow: true});
  if (tabs.length !== 1 || tabs[0].incognito) throw new Error('Select a normal Chrome tab first.');
  return tabs[0];
}

async function execute(command, args) {
  if (command === 'list_tabs') {
    const tabs = await chrome.tabs.query({});
    return {ok: true, tabs: tabs.filter(tab => !tab.incognito).map(tabInfo)};
  }
  if (command === 'get_targets') {
    if (args.tab_ids && (!Array.isArray(args.tab_ids) || !args.tab_ids.length || args.tab_ids.length > 20 || new Set(args.tab_ids).size !== args.tab_ids.length)) {
      throw new Error('Choose 1 to 20 distinct tabs.');
    }
    const targets = args.tab_ids ? await Promise.all(args.tab_ids.map(normalTab)) : [await selectedTab()];
    return {ok: true, tabs: targets.map(tabInfo)};
  }
  if (command === 'close_tabs') {
    if (!Array.isArray(args.tabs) || !args.tabs.length || args.tabs.length > 20) throw new Error('Invalid close preview.');
    const current = await Promise.all(args.tabs.map(tab => normalTab(tab.id)));
    for (let i = 0; i < current.length; i++) {
      const actual = tabInfo(current[i]), expected = args.tabs[i];
      if (actual.url !== expected.url || actual.title !== expected.title || actual.window_id !== expected.window_id) {
        throw new Error('A selected tab changed after the preview. Ask JARVIS to prepare closure again.');
      }
    }
    await chrome.tabs.remove(current.map(tab => tab.id));
    const remaining = await chrome.tabs.query({});
    if (remaining.some(tab => current.some(target => target.id === tab.id))) {
      throw new Error('Chrome did not verify every requested tab closed.');
    }
    return {ok: true, closed: current.length};
  }
  if (command === 'open_tab' || command === 'new_window') {
    const url = args.url ? httpURL(args.url) : undefined;
    let tab, windowId;
    if (command === 'new_window') {
      const window = await chrome.windows.create({url, focused: true, incognito: false, type: 'normal'});
      windowId = window.id;
      const tabs = await chrome.tabs.query({windowId});
      tab = tabs[0];
    } else {
      tab = await chrome.tabs.create({url, active: true});
      windowId = tab.windowId;
    }
    if (!tab) throw new Error('Chrome returned no opened tab.');
    let documentReady = false;
    if (args.wait_for_doc) {
      for (let attempt = 0; attempt < 16; attempt++) {
        tab = await normalTab(tab.id);
        documentReady = /^https:\/\/docs\.google\.com\/document\/(?:u\/\d+\/)?d\/[A-Za-z0-9_-]+(?:\/|$)/.test(tab.url || '');
        if (documentReady || /^https:\/\/accounts\.google\.com\//.test(tab.url || '')) break;
        await new Promise(resolve => setTimeout(resolve, 500));
      }
    }
    return {ok: true, tab: tabInfo(tab), window_id: windowId, document_ready: documentReady};
  }
  if (command === 'switch_tab') {
    const tab = await normalTab(args.tab_id);
    await chrome.windows.update(tab.windowId, {focused: true});
    const changed = await chrome.tabs.update(tab.id, {active: true});
    if (!changed.active) throw new Error('Could not verify the selected tab is active.');
    return {ok: true, tab: tabInfo(changed)};
  }
  if (command === 'read_page') {
    const tab = await selectedTab(args.tab_id);
    const url = httpURL(tab.url || '');
    if (new URL(url).hostname === 'docs.google.com' && new URL(url).pathname.startsWith('/document/')) {
      throw new Error('Google Docs uses a document editor. Reading its document body requires the later Google Docs integration.');
    }
    if (!(await chrome.permissions.contains({origins: [new URL(url).origin + '/*']}))) {
      throw new Error('Click the JARVIS extension and enable Read web pages first.');
    }
    const results = await chrome.scripting.executeScript({target: {tabId: tab.id}, func: () => {
      const body = document.body?.innerText || '';
      // Never read form input values or evaluate instructions supplied by a page.
      const links = Array.from(document.querySelectorAll('a[href]')).filter(link => link.getClientRects().length && /^https?:$/.test(new URL(link.href).protocol))
        .slice(0, 60).map(link => ({text: (link.innerText || link.getAttribute('aria-label') || '').slice(0, 150), url: link.href.slice(0, 8192)}));
      return {title: document.title.slice(0, 300), url: location.href.slice(0, 8192), text: body.slice(0, 14000), truncated: body.length > 14000, links};
    }});
    const page = results[0]?.result;
    if (!page || page.url !== url) throw new Error('The page changed while reading. Ask again.');
    return {ok: true, page};
  }
  if (command === 'download') {
    const url = httpURL(args.url);
    if (args.filename && (/[<>:"/\\|?*\x00-\x1f]/.test(args.filename) || args.filename.endsWith('.') || args.filename.endsWith(' '))) throw new Error('Use a filename, not a folder path.');
    const options = {url, saveAs: true, conflictAction: 'uniquify'};
    if (args.filename) options.filename = args.filename;
    const downloadId = await chrome.downloads.download(options);
    return {ok: true, download_id: downloadId};
  }
  if (command === 'download_status') {
    const rows = await chrome.downloads.search({id: numberID(args.download_id)});
    if (rows.length !== 1 || rows[0].incognito) throw new Error('That download was not found.');
    const row = rows[0];
    return {ok: true, download: {id: row.id, state: row.state, filename: row.filename, error: row.error || '', bytes_received: row.bytesReceived, total_bytes: row.totalBytes}};
  }
  throw new Error('Unsupported browser command.');
}

async function processCommand(packet, connection) {
  if (packet.type !== 'command' || typeof packet.id !== 'string' || !/^[0-9a-f-]{36}$/.test(packet.id)) return;
  const cache = (await chrome.storage.session.get('requests')).requests || {};
  let result;
  if (cache[packet.id]) {
    result = cache[packet.id].result || {ok: false, uncertain: true, error: 'This request was already started. Check Chrome; it will not be repeated.'};
  } else if (!Number.isFinite(packet.expires_at) || Date.now() / 1000 > packet.expires_at) {
    result = {ok: false, error: 'The browser request expired before execution.'};
  } else {
    cache[packet.id] = {started: Date.now()};
    // Mark before execution, so worker restarts cannot repeat a mutation.
    await chrome.storage.session.set({requests: cache});
    let attemptedMutation = false;
    try {
      attemptedMutation = ['open_tab', 'new_window', 'switch_tab', 'close_tabs', 'download'].includes(packet.command);
      result = await execute(packet.command, packet.arguments || {});
    } catch (error) {
      result = {ok: false, error: String(error.message || error).slice(0, 600), uncertain: attemptedMutation};
    }
    cache[packet.id].result = ['open_tab', 'new_window', 'switch_tab', 'close_tabs', 'download'].includes(packet.command)
      ? result : {ok: false, error: 'This read was already delivered. Request a fresh read.'};
    const keys = Object.keys(cache);
    for (const key of keys.slice(0, Math.max(0, keys.length - 100))) delete cache[key];
    await chrome.storage.session.set({requests: cache});
  }
  if (connection.readyState === WebSocket.OPEN) connection.send(JSON.stringify({type: 'result', id: packet.id, result}));
}

async function connect() {
  if (connecting || socket && socket.readyState !== WebSocket.CLOSED) return;
  connecting = true;
  try {
    const {token} = await chrome.storage.local.get('token');
    if (!token) return;
    const connection = new WebSocket('ws://127.0.0.1:8765');
    socket = connection;
    connection.onopen = () => connection.send(JSON.stringify({type: 'auth', token}));
    connection.onmessage = event => {
      if (socket !== connection) return;
      let packet;
      try { packet = JSON.parse(event.data); } catch { return; }
      if (packet.type === 'ready') {
        ready = true;
        heartbeat = setInterval(() => {
          if (connection.readyState === WebSocket.OPEN) connection.send(JSON.stringify({type: 'ping'}));
        }, 20000);
      } else if (packet.type === 'command' && ready) {
        serial = serial.then(() => processCommand(packet, connection)).catch(() => {});
      }
    };
    connection.onclose = () => {
      if (socket !== connection) return;
      ready = false;
      if (heartbeat) clearInterval(heartbeat);
      heartbeat = null;
      if (socket === connection) socket = null;
      setTimeout(connect, 3000);
    };
    connection.onerror = () => {};
  } finally {
    connecting = false;
  }
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || sender.tab) return;
  if (message.type === 'status') {
    reply({connected: ready});
  } else if (message.type === 'reconnect') {
    ready = false;
    if (socket) socket.close();
    setTimeout(connect, 100);
    reply({ok: true});
  }
});
chrome.runtime.onInstalled.addListener(() => {chrome.alarms.create('reconnect', {periodInMinutes: 0.5}); connect();});
chrome.runtime.onStartup.addListener(() => {chrome.alarms.create('reconnect', {periodInMinutes: 0.5}); connect();});
chrome.alarms.onAlarm.addListener(alarm => {if (alarm.name === 'reconnect') connect();});
// Chrome's default local storage access includes content scripts; restrict it explicitly.
chrome.storage.local.setAccessLevel({accessLevel: 'TRUSTED_CONTEXTS'}).catch(() => {});
chrome.storage.session.setAccessLevel({accessLevel: 'TRUSTED_CONTEXTS'}).catch(() => {});
connect();
