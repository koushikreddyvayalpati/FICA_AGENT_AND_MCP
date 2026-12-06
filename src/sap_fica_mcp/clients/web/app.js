'use strict';
const $ = id => document.getElementById(id);
const history = [];
let controller;
let resumeToken = null;
function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}
const display = value => value === null || value === undefined ? '—' : typeof value === 'object' ? JSON.stringify(value) : String(value);
function renderResult(container, event) {
  const data = event.presentation;
  container.append(el('h2', data.status === 'PASS' ? 'Summary' : 'Request needs attention'));
  const list = el('ul', undefined, 'summary');
  data.summary.forEach(text => list.append(el('li', text)));
  container.append(list);
  if (data.mode === 'mock') container.append(el('p', 'Synthetic test results — not live SAP evidence.', 'warning'));
  data.sections.forEach(section => {
    container.append(el('h3', section.title), el('p', `Source: ${section.source} · ${section.status}`, 'source'));
    if (section.scope) container.append(el('p', Object.entries(section.scope).map(([key, value]) => `${key.replaceAll('_', ' ')}: ${display(value)}`).join(' · '), 'source'));
    section.notes.forEach(note => container.append(el('p', note, 'warning')));
    section.tables.forEach(dataTable => {
      if (!dataTable.rows.length) { container.append(el('p', `${dataTable.title}: no matching records.`, 'empty')); return; }
      const wrap = el('div', undefined, 'table-wrap'); wrap.tabIndex = 0;
      wrap.setAttribute('role', 'region'); wrap.setAttribute('aria-label', dataTable.title);
      const table = el('table'); table.append(el('caption', dataTable.title));
      const head = el('thead'), tr = el('tr');
      dataTable.columns.forEach(key => {const th = el('th', key.replaceAll('_', ' ')); th.scope = 'col'; tr.append(th);});
      head.append(tr); table.append(head);
      const body = el('tbody');
      dataTable.rows.forEach((row, index) => {
        const tr = el('tr');
        dataTable.columns.forEach(key => {
          const td = el('td');
          const badges = dataTable.cell_formats?.[index]?.[key];
          if (badges?.length) {
            badges.forEach(badge => {
              const tone = ['success', 'info', 'warning', 'danger', 'neutral'].includes(badge.tone) ? badge.tone : 'neutral';
              const chip = el('span', badge.label, `status-badge status-${tone}`);
              chip.title = badge.title; chip.setAttribute('aria-label', `${badge.label}. ${badge.title}`); td.append(chip);
            });
          } else td.textContent = display(row[key]);
          tr.append(td);
        });
        body.append(tr);
      });
      table.append(body); wrap.append(table); container.append(wrap);
    });
  });
  if (data.brief && !data.summary.includes(data.brief)) {
    container.append(el('h2', 'What this means'), el('p', data.brief, 'brief'));
  }
  const metadata = data.sections.flatMap(section => (section.details || []).map(table => ({source:section.source, ...table})));
  if (metadata.length) {
    const details = el('details'); details.append(el('summary', 'Source scope and retrieval details'), el('pre', JSON.stringify(metadata, null, 2))); container.append(details);
  }
  const detail = el('details'); detail.append(el('summary', data.display_columns?.length ? 'Full source response (all returned fields)' : 'Full agent response'), el('pre', event.response)); container.append(detail);
}
function busy(value) {
  $('send').disabled = value; $('reset').disabled = value; $('stop').hidden = !value;
  $('question').disabled = value;
  document.querySelectorAll('[data-template]').forEach(button => button.disabled = value);
}
document.querySelectorAll('[data-template]').forEach(button => button.addEventListener('click', () => {
  $('question').value = button.dataset.template; $('question').focus();
}));
$('reset').addEventListener('click', async () => {
  if (resumeToken) {
    try {
      const response = await fetch('/api/cancel', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({resume_token:resumeToken})});
      if (!response.ok) { $('notice').textContent = 'Could not cancel the paused request. Please retry.'; return; }
    } catch { $('notice').textContent = 'Could not reach the server to cancel. Please retry.'; return; }
  }
  resumeToken = null; history.length = 0; $('conversation').replaceChildren(); $('notice').textContent = ''; $('question').value = ''; $('question').focus();});
$('stop').addEventListener('click', () => controller?.abort());
$('chat').addEventListener('submit', async event => {
  event.preventDefault();
  const question = $('question').value.trim(); if (!question || controller) return;
  if (/\[(account|YYYY-MM-DD)\]/.test(question)) { $('notice').textContent = 'Replace the account and date placeholders before sending.'; return; }
  history.push({role: 'user', content: question});
  $('conversation').append(el('div', question, 'question'));
  const reply = el('article', undefined, 'reply'); reply.setAttribute('aria-label', 'Agent response');
  const steps = el('ol', undefined, 'steps'); steps.setAttribute('aria-label', 'Execution progress');
  reply.append(steps); $('conversation').append(reply);
  const stepNodes = new Map();
  controller = new AbortController(); busy(true); $('notice').textContent = 'Request started';
  let finished = false;
  try {
    const response = await fetch('/api/chat', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({messages:history.slice(-40), interactive:true, resume_token:resumeToken}), signal:controller.signal});
    if (!response.ok || !response.body) throw new Error('The request could not start. Please try again.');
    const reader = response.body.getReader(), decoder = new TextDecoder(); let buffer = '';
    while (true) {
      const {value, done} = await reader.read();
      buffer += decoder.decode(value, {stream:!done});
      let boundary;
      while ((boundary = buffer.indexOf('\n\n')) >= 0) {
        const frame = buffer.slice(0, boundary); buffer = buffer.slice(boundary + 2);
        const data = frame.split('\n').filter(line => line.startsWith('data: ')).map(line => line.slice(6)).join('\n');
        if (!data) continue;
        const message = JSON.parse(data);
        if (message.type === 'step') {
          let node = stepNodes.get(message.step);
          if (!node) {node = el('li'); stepNodes.set(message.step, node); steps.append(node);}
          node.textContent = message.message; node.dataset.status = message.status;
          $('notice').textContent = message.message;
        } else if (message.type === 'interrupt') {
          finished = true; resumeToken = message.resume_token;
          for (const node of stepNodes.values()) if (node.dataset.status === 'running') node.dataset.status = 'paused';
          if (message.presentation?.sections?.length) renderResult(reply, message);
          reply.append(el('h2', 'Clarification needed'), el('p', message.question));
          reply.append(el('p', 'Paused — answer below to continue, or start a new conversation.', 'warning'));
          $('notice').textContent = 'Waiting for your clarification';
        } else if (message.type === 'result') {
          resumeToken = null;
          finished = true;
          for (const node of stepNodes.values()) if (node.dataset.status === 'running') node.dataset.status = 'failed';
          renderResult(reply, message); $('notice').textContent = 'Response ready';
        } else if (message.type === 'error') throw new Error(message.message);
      }
      if (done) break;
    }
    if (!finished) throw new Error('Connection ended before the response completed. Please retry.');
    $('question').value = '';
  } catch (error) {
    resumeToken = null;
    const text = error.name === 'AbortError' ? 'Request stopped. No complete response was received.' : error.message;
    for (const node of stepNodes.values()) if (node.dataset.status === 'running') node.dataset.status = 'failed';
    reply.append(el('p', text, 'warning')); $('notice').textContent = text;
  } finally {controller = null; busy(false); $('question').focus();}
});
