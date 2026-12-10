const ui = Object.fromEntries([
  'sidebar', 'new-chat', 'menu', 'history', 'chat-title', 'connection', 'connection-text',
  'chat-body', 'welcome', 'transcript', 'composer', 'question', 'send',
  'delete-dialog', 'delete-description', 'delete-error', 'cancel-delete', 'confirm-delete',
].map((id) => [id, document.getElementById(id)]));

const storageKey = 'drop-ship-chat-v2';
const pending = new Set();
const restored = loadHistory();
let conversations = restored.conversations;
let activeId = restored.activeId;
let deleteTarget = null;
let removeBrowserCopy = false;

function loadHistory() {
  try {
    // Discard browser copies from before the chat service reset.
    sessionStorage.removeItem('drop-ship-chat');
    const saved = JSON.parse(sessionStorage.getItem(storageKey));
    if (saved && Array.isArray(saved.conversations)) return saved;
  } catch {
    // Chat still works when session storage is disabled.
  }
  return { conversations: [], activeId: null };
}

function saveHistory() {
  try {
    sessionStorage.setItem(storageKey, JSON.stringify({ conversations, activeId }));
  } catch {
    // Keep the current session usable when storage is full or disabled.
  }
}

function activeChat() {
  return conversations.find((chat) => chat.id === activeId);
}

function openChat(chat) {
  const previous = activeChat();
  if (previous) previous.draft = ui.question.value;
  activeId = chat.id;
  ui.question.value = chat.draft || '';
  ui.sidebar.classList.remove('open');
  ui.menu.setAttribute('aria-expanded', 'false');
  refreshComposer();
  render();
}

function newChat() {
  const existing = conversations.find((chat) => chat.messages.length === 0);
  if (existing) {
    openChat(existing);
    return;
  }
  const chat = { id: crypto.randomUUID(), title: 'New conversation', token: null, messages: [] };
  conversations.unshift(chat);
  openChat(chat);
}

function confirmDeleteChat(chat) {
  deleteTarget = chat;
  removeBrowserCopy = !chat.token;
  ui['delete-description'].textContent = chat.token
    ? `Permanently delete “${chat.title}” and its messages?`
    : `Remove “${chat.title}” from this browser?`;
  ui['delete-error'].hidden = true;
  ui['confirm-delete'].textContent = chat.token ? 'Delete chat' : 'Remove chat';
  ui['delete-dialog'].showModal();
}

async function deleteChat() {
  const chat = deleteTarget;
  if (!chat || pending.has(chat.id)) return;
  const confirmation = ui['confirm-delete'];
  const cancel = ui['cancel-delete'];
  confirmation.disabled = true;
  cancel.disabled = true;
  ui['delete-error'].hidden = true;

  try {
    if (!removeBrowserCopy) {
      const response = await fetch(`/api/chat/${encodeURIComponent(chat.token)}`, { method: 'DELETE' });
      if (response.status === 410) {
        removeBrowserCopy = true;
        ui['delete-description'].textContent = 'This conversation expired. This session can only remove the browser copy.';
        confirmation.textContent = 'Remove from browser';
        return;
      }
      if (!response.ok) {
        const body = await response.json();
        throw new Error(typeof body.detail === 'string' ? body.detail : 'The chat could not be deleted.');
      }
    }
    conversations = conversations.filter((conversation) => conversation.id !== chat.id);
    ui['delete-dialog'].close();
    if (activeId === chat.id) {
      if (conversations.length) openChat(conversations[0]);
      else newChat();
      ui.question.focus();
    } else {
      render();
      ui['new-chat'].focus();
    }
  } catch (error) {
    ui['delete-error'].textContent = error instanceof TypeError ? 'The chat service could not be reached. Please try again.' : error.message;
    ui['delete-error'].hidden = false;
  } finally {
    confirmation.disabled = false;
    cancel.disabled = false;
  }
}

function appendInline(parent, text) {
  let offset = 0;
  for (const match of text.matchAll(/\*\*([^*\n]+)\*\*|`([^`\n]+)`/g)) {
    parent.append(document.createTextNode(text.slice(offset, match.index)));
    const element = document.createElement(match[1] ? 'strong' : 'code');
    element.textContent = match[1] || match[2];
    parent.append(element);
    offset = match.index + match[0].length;
  }
  parent.append(document.createTextNode(text.slice(offset)));
}

function appendTable(parent, lines) {
  const wrapper = document.createElement('div');
  wrapper.className = 'table-wrap';
  const table = document.createElement('table');
  const header = table.createTHead().insertRow();
  const body = table.createTBody();
  const cells = (line) => line.trim().replace(/^\||\|$/g, '').split('|');
  for (const text of cells(lines[0])) {
    const cell = document.createElement('th');
    cell.scope = 'col';
    appendInline(cell, text.trim());
    header.append(cell);
  }
  for (const line of lines.slice(2)) {
    const row = body.insertRow();
    for (const text of cells(line)) appendInline(row.insertCell(), text.trim());
  }
  wrapper.append(table);
  parent.append(wrapper);
}

function appendAnswer(parent, answer) {
  for (const block of answer.trim().split(/\n\s*\n/)) {
    const lines = block.split('\n');
    if (lines.length >= 2 && lines[0].includes('|') && /^\s*\|?\s*:?-{3,}.*\|/.test(lines[1])) {
      appendTable(parent, lines);
    } else if (lines.every((line) => /^\s*[-*] /.test(line))) {
      const list = document.createElement('ul');
      for (const line of lines) {
        const item = document.createElement('li');
        appendInline(item, line.replace(/^\s*[-*] /, ''));
        list.append(item);
      }
      parent.append(list);
    } else {
      const paragraph = document.createElement('p');
      appendInline(paragraph, block);
      parent.append(paragraph);
    }
  }
}

function messageElement(message) {
  const element = document.createElement('article');
  element.className = `message ${message.role}`;
  const label = document.createElement('span');
  label.className = 'message-label';
  label.textContent = message.role === 'user' ? 'You' : 'Drop Ship';
  const content = document.createElement('div');
  content.className = 'message-content';
  if (message.role === 'assistant') appendAnswer(content, message.text);
  else content.textContent = message.text;
  element.append(label, content);
  return element;
}

function renderHistory() {
  ui.history.replaceChildren(...conversations.map((conversation) => {
    const item = document.createElement('li');
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'history-title';
    button.textContent = conversation.title;
    button.title = conversation.title;
    if (conversation.id === activeId) button.setAttribute('aria-current', 'true');
    button.addEventListener('click', () => openChat(conversation));
    item.append(button);
    if (conversation.messages.length || conversation.draft) {
      const remove = document.createElement('button');
      remove.type = 'button';
      remove.className = 'delete-chat';
      remove.setAttribute('aria-label', `Delete chat: ${conversation.title}`);
      remove.title = 'Delete chat';
      remove.textContent = '×';
      remove.disabled = pending.has(conversation.id);
      remove.addEventListener('click', () => confirmDeleteChat(conversation));
      item.append(remove);
    }
    return item;
  }));
}

function render() {
  const chat = activeChat();
  ui['chat-title'].textContent = chat.title;
  renderHistory();
  ui.welcome.hidden = chat.messages.length > 0;
  ui.transcript.hidden = !ui.welcome.hidden;
  ui.transcript.replaceChildren(...chat.messages.map(messageElement));
  if (pending.has(chat.id)) {
    ui.transcript.append(messageElement({ role: 'waiting', text: 'Looking up your request…' }));
  }
  ui['chat-body'].scrollTop = ui['chat-body'].scrollHeight;
  saveHistory();
}

function refreshComposer() {
  const busy = pending.has(activeId);
  ui.send.disabled = busy || !ui.question.value.trim();
  ui.composer.setAttribute('aria-busy', String(busy));
  ui.question.style.height = 'auto';
  ui.question.style.height = `${Math.min(160, Math.max(51, ui.question.scrollHeight))}px`;
}

async function sendMessage(event) {
  event.preventDefault();
  const chat = activeChat();
  const message = ui.question.value.trim();
  if (!message || pending.has(chat.id)) return;
  if (chat.messages.length === 0) chat.title = message.replace(/\s+/g, ' ').slice(0, 72);
  chat.messages.push({ role: 'user', text: message });
  chat.draft = '';
  ui.question.value = '';
  pending.add(chat.id);
  refreshComposer();
  render();
  try {
    const response = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message, conversation_id: chat.token }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'The message could not be sent.');
    chat.token = data.conversation_id;
    chat.messages.push({ role: 'assistant', text: data.answer });
  } catch (error) {
    const message = error instanceof TypeError ? 'The chat service could not be reached. Please try again.' : error.message;
    chat.messages.push({ role: 'error', text: message });
  } finally {
    pending.delete(chat.id);
    refreshComposer();
    if (activeId === chat.id) render();
    else {
      renderHistory();
      saveHistory();
    }
  }
}

async function checkConnection() {
  let connected = false;
  try {
    const response = await fetch('/api/health', { cache: 'no-store' });
    connected = response.ok && (await response.json()).connected;
  } catch {
    // Keep status visible when the API is unreachable.
  }
  ui.connection.dataset.state = connected ? 'online' : 'offline';
  ui['connection-text'].textContent = connected ? 'Connected' : 'Disconnected';
}

ui['new-chat'].addEventListener('click', () => { newChat(); ui.question.focus(); });
ui['cancel-delete'].addEventListener('click', () => ui['delete-dialog'].close());
ui['confirm-delete'].addEventListener('click', deleteChat);
ui['delete-dialog'].addEventListener('cancel', (event) => {
  if (ui['confirm-delete'].disabled) event.preventDefault();
});
ui.menu.addEventListener('click', () => {
  const expanded = ui.sidebar.classList.toggle('open');
  ui.menu.setAttribute('aria-expanded', String(expanded));
});
ui.composer.addEventListener('submit', sendMessage);
ui.question.addEventListener('input', refreshComposer);
ui.question.addEventListener('keydown', (event) => {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
  event.preventDefault();
  if (!ui.send.disabled) ui.composer.requestSubmit();
});
for (const button of document.querySelectorAll('[data-prompt]')) {
  button.addEventListener('click', () => {
    ui.question.value = button.dataset.prompt;
    refreshComposer();
    ui.question.focus();
  });
}

if (activeChat()) {
  ui.question.value = activeChat().draft || '';
  refreshComposer();
  render();
} else newChat();
checkConnection();
setInterval(checkConnection, 30000);
