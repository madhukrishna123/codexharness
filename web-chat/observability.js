const byId = (id) => document.getElementById(id);
const number = new Intl.NumberFormat();
const dateTime = new Intl.DateTimeFormat(undefined, { dateStyle: 'short', timeStyle: 'medium' });
const percent = new Intl.NumberFormat(undefined, { style: 'percent', maximumFractionDigits: 1 });
const requestId = byId('request-id');
const turnList = byId('turn-list');
const tracePanel = byId('trace');
const traceEmpty = byId('trace-empty');
let recentTurns = [];
let selectedId = '';
let conversationKey = '';
let summaryVersion = 0;
let traceVersion = 0;

const labels = {
  completed: 'Completed', no_matches: 'No matches', ok: 'Matched', database_error: 'Lookup failed',
  tool_error: 'Tool error', agent_failed: 'Agent turn failed', app_server_unavailable: 'App Server unavailable',
  timeout: 'Timed out', internal_error: 'Internal error', invalid_request: 'Invalid request',
  conversation_expired: 'Conversation expired', thread_busy: 'Conversation busy',
  request_rejected: 'Request rejected', too_many_matches: 'Too many matches',
  invalid_input: 'Invalid input', unknown: 'Outcome unavailable',
};
const toolNames = {
  find_drop_ship_orders: 'Drop-ship lookup', get_sales_order: 'Sales order lookup',
  get_purchase_order: 'Purchase order lookup', get_asn: 'ASN lookup', other_mcp_tool: 'Other MCP tool',
};
const referenceNames = { sales_order: 'Sales order', purchase_order: 'Purchase order', asn: 'ASN' };
const eventNames = {
  turn_started: 'Agent turn started', model_work_started: 'Model work started',
  tool_requested: 'MCP tool requested', tool_completed: 'MCP tool returned',
  answer_ready: 'Final answer ready', turn_completed: 'Agent turn completed',
  retrying: 'Retry reported', model_rerouted: 'Model changed during turn',
};

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function duration(ms) {
  if (ms == null) return '—';
  return ms < 1000 ? `${number.format(ms)} ms` : `${(ms / 1000).toFixed(2)} s`;
}

function outcome(turn) {
  if (turn.outcome !== 'completed') return labels[turn.outcome] || 'Outcome unavailable';
  if (turn.tool_errors) return 'Lookup failed';
  if (turn.no_matches) return 'No matches';
  if (turn.tool_count === 0) return 'No lookup performed';
  return 'Completed';
}

async function getJSON(url) {
  const response = await fetch(url, { cache: 'no-store' });
  if (!response.ok) {
    const body = await response.json();
    throw new Error(typeof body.detail === 'string' ? body.detail : 'Observability data is unavailable.');
  }
  return response.json();
}

function renderRecent() {
  turnList.replaceChildren(...recentTurns.map((turn) => {
    const item = element('li');
    const button = element('button');
    button.type = 'button';
    if (turn.request_id === selectedId) button.setAttribute('aria-current', 'true');
    const label = element('span', undefined, 'ops-turn-label');
    label.append(element('strong', outcome(turn)), element('small', dateTime.format(turn.started_at * 1000)));
    button.append(label, element('span', duration(turn.elapsed_ms), 'ops-time'));
    button.addEventListener('click', () => showTurn(turn.request_id));
    item.append(button);
    return item;
  }));
  turnList.hidden = recentTurns.length === 0;
  byId('turns-empty').hidden = !turnList.hidden;
  byId('turns-empty').textContent = 'No chat requests in this view yet.';
}

function clearSummary() {
  for (const id of ['turn-count', 'error-rate', 'p50', 'p95']) byId(id).textContent = '—';
  byId('lookup-rows').replaceChildren();
  byId('mcp-activity').replaceChildren();
  recentTurns = [];
  renderRecent();
}

async function loadSummary() {
  const version = ++summaryVersion;
  const error = byId('summary-error');
  error.hidden = true;
  const params = new URLSearchParams({ window: byId('window').value });
  if (conversationKey) params.set('conversation_key', conversationKey);
  byId('conversation-filter').hidden = !conversationKey;
  byId('conversation-filter-label').textContent = conversationKey ? `Conversation ${conversationKey.slice(0, 8)}` : '';
  try {
    const summary = await getJSON(`/api/observability?${params}`);
    if (version !== summaryVersion) return;
    byId('turn-count').textContent = number.format(summary.count);
    byId('error-rate').textContent = summary.count ? percent.format(summary.errors / summary.count) : '—';
    byId('p50').textContent = duration(summary.latency_ms.p50);
    byId('p95').textContent = duration(summary.latency_ms.p95);
    recentTurns = summary.recent_turns;
    renderRecent();
    const mcp = summary.mcp_activity;
    const activityRow = element('tr');
    const other = mcp.calls - mcp.matched - mcp.no_matches - mcp.errors;
    activityRow.append(...[mcp.calls, mcp.matched, mcp.no_matches, mcp.errors, other, mcp.completed_without_calls]
      .map((value) => element('td', number.format(value))));
    byId('mcp-activity').replaceChildren(activityRow);
    byId('lookup-rows').replaceChildren(...summary.lookups.map((source) => {
      const row = element('tr');
      const label = element('th', 'Fixture');
      label.scope = 'row';
      if (source.count === 0) {
        const missing = element('td', 'No service telemetry received in this time window.', 'ops-no-samples');
        missing.colSpan = 5;
        row.append(label, missing);
        return row;
      }
      row.append(label, ...[number.format(source.count), number.format(source.no_matches),
        number.format(source.errors), duration(source.latency_ms.p50), duration(source.latency_ms.p95)]
        .map((value) => element('td', value)));
      return row;
    }));
  } catch (failure) {
    if (version !== summaryVersion) return;
    clearSummary();
    error.textContent = failure.message;
    error.hidden = false;
  }
}

function timelineStage(name, ms, elapsed, hint) {
  const stage = element('li');
  stage.append(element('span', name), element('strong', duration(ms), 'ops-time'));
  if (ms != null) {
    const bar = element('div', undefined, 'ops-bar');
    const fill = element('span');
    fill.style.width = `${Math.min(100, Math.max(1, 100 * ms / Math.max(elapsed, 1)))}%`;
    bar.setAttribute('aria-hidden', 'true');
    bar.append(fill);
    stage.append(bar);
  }
  if (hint) stage.append(element('small', hint));
  return stage;
}

function renderTrace(turn) {
  const meta = element('div', undefined, 'ops-trace-meta');
  meta.append(element('code', turn.request_id));
  if (turn.conversation_key) {
    const group = element('button', 'Show this conversation');
    group.type = 'button';
    group.addEventListener('click', () => {
      conversationKey = turn.conversation_key;
      loadSummary();
    });
    meta.append(group);
  }
  const timings = element('ol', undefined, 'ops-stages');
  const thread = { new: 'Started a new thread', resumed: 'Resumed an existing thread' }[turn.thread_mode];
  timings.append(timelineStage(`HTTP ${turn.http_status} · ${labels[turn.outcome] || 'Request'}`, turn.elapsed_ms, turn.elapsed_ms));
  if (turn.connect_ms != null) timings.append(timelineStage('Connect to App Server', turn.connect_ms, turn.elapsed_ms));
  if (turn.thread_setup_ms != null) timings.append(timelineStage('Set up the Codex thread', turn.thread_setup_ms, turn.elapsed_ms, thread));
  if (turn.agent_ms != null) timings.append(timelineStage('Run the agent turn', turn.agent_ms, turn.elapsed_ms));
  const tools = element('ol', undefined, 'ops-stages');
  if (!turn.tool_calls.length) tools.append(element('li', 'No lookup performed'));
  for (const call of turn.tool_calls) {
    const details = [referenceNames[call.reference_type]];
    if (call.matched_orders != null) {
      details.push(`${number.format(call.matched_orders)} matched ${call.matched_orders === 1 ? 'order' : 'orders'}`);
    }
    details.push(`Reported ${duration(call.offset_ms)} after the request started`);
    tools.append(timelineStage(`${toolNames[call.tool]} · ${labels[call.outcome] || 'Outcome unavailable'}`,
      call.duration_ms, turn.elapsed_ms, details.filter(Boolean).join(' · ')));
  }
  const events = element('ol', undefined, 'ops-events');
  for (const event of turn.agent_events || []) {
    const name = eventNames[event.event];
    const detail = event.event === 'turn_completed'
      ? ({ failed: 'Failed', interrupted: 'Interrupted' }[event.detail] || '')
      : (toolNames[event.detail] || labels[event.detail] || '');
    const line = element('li');
    line.append(element('span', detail ? `${name} · ${detail}` : name),
      element('span', `+${duration(event.offset_ms)}`, 'ops-time'));
    events.append(line);
  }
  const eventContent = events.childElementCount ? events : element('p', 'No loop events were captured for this turn.');
  const tokens = [turn.input_tokens, turn.cached_input_tokens, turn.output_tokens];
  const usage = tokens.every((value) => value == null) ? 'No token usage was reported.'
    : ['input', 'cached input', 'output'].map((label, index) => `${tokens[index] == null ? '—' : number.format(tokens[index])} ${label}`).join(' · ');
  tracePanel.replaceChildren(meta, element('h3', 'Agent loop'), eventContent, element('h3', 'Timings'), timings,
    element('h3', 'MCP calls within the agent turn'), tools,
    element('h3', 'Latest reported token sample'), element('p', usage));
}

async function showTurn(id) {
  const version = ++traceVersion;
  selectedId = id;
  requestId.value = id;
  renderRecent();
  tracePanel.hidden = true;
  traceEmpty.hidden = false;
  traceEmpty.textContent = 'Loading turn…';
  try {
    const turn = await getJSON(`/api/observability/turns/${encodeURIComponent(id)}`);
    if (version !== traceVersion) return;
    renderTrace(turn);
    tracePanel.hidden = false;
    traceEmpty.hidden = true;
  } catch (error) {
    if (version === traceVersion) traceEmpty.textContent = error.message;
  }
}

byId('find-turn').addEventListener('submit', (event) => {
  event.preventDefault();
  showTurn(requestId.value.trim().toLowerCase());
});
byId('window').addEventListener('change', loadSummary);
byId('refresh').addEventListener('click', loadSummary);
byId('clear-filter').addEventListener('click', () => {
  conversationKey = '';
  loadSummary();
});
loadSummary();
