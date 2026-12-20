"use strict";
const origins = ['http://*/*', 'https://*/*'];
const message = document.getElementById('message');
async function refresh() {
  const status = await chrome.runtime.sendMessage({type: 'status'});
  document.getElementById('status').textContent = status?.connected ? 'Connected · Chrome is ready' : 'Disconnected · Start JARVIS, then reconnect';
}
document.getElementById('save').addEventListener('click', async () => {
  const token = document.getElementById('token').value.trim();
  if (!/^[A-Za-z0-9_-]{40,100}$/.test(token)) {message.textContent = 'Paste the complete pairing code from setup_chrome.py.'; return;}
  await chrome.storage.local.set({token});
  document.getElementById('token').value = '';
  await chrome.runtime.sendMessage({type: 'reconnect'});
  message.textContent = 'Pairing saved. Keep this Chrome profile open while using JARVIS.';
  setTimeout(refresh, 1500);
});
document.getElementById('reading').addEventListener('click', async () => {
  const granted = await chrome.permissions.request({origins});
  message.textContent = granted ? 'Reading enabled. JARVIS reads pages only when you ask.' : 'Permission declined. Tab control is still available.';
});
document.getElementById('disable').addEventListener('click', async () => {
  await chrome.permissions.remove({origins});
  message.textContent = 'Page reading disabled.';
});
document.getElementById('disconnect').addEventListener('click', async () => {
  await chrome.storage.local.remove('token');
  await chrome.runtime.sendMessage({type: 'reconnect'});
  message.textContent = 'Pairing removed from this Chrome profile.';
  setTimeout(refresh, 500);
});
refresh().catch(() => {document.getElementById('status').textContent = 'Open the popup again to check the connection.';});
