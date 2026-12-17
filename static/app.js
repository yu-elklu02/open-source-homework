/* 会员权益核验助手演示台前端逻辑。无外部依赖，模型调用走本地托管的 WorkBuddy SDK。 */
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

let currentUser = {role: 'cashier', user: 'guest'};
let cloud = null;
let models = [];
let graphData = null;

async function api(path, options = {}) {
  const r = await fetch(path, {headers: {'Content-Type': 'application/json', ...(options.headers || {})}, ...options});
  return r.json();
}

function canEdit() { return currentUser.role === 'admin' || currentUser.role === 'operator'; }
function canAudit() { return currentUser.role === 'admin'; }

function applyRole() {
  $('who').textContent = `${currentUser.user} · ${currentUser.role}`;
  document.querySelectorAll('[data-role]').forEach(el => {
    const need = el.getAttribute('data-role');
    el.style.display = (need === 'admin' && !canAudit()) || (need === 'operator' && !canEdit()) ? 'none' : '';
  });
}

/* ---------------- 登录 ---------------- */
async function initAuth() {
  const me = await api('/api/v1/auth/me');
  if (me.ok) currentUser = me.data;
  applyRole();
  if (currentUser.user === 'guest' && !localStorage.getItem('wb_demo_decided')) {
    $('login-mask').classList.remove('hidden');
  }
}
$('login-open').onclick = () => $('login-mask').classList.remove('hidden');
$('login-btn').onclick = async () => {
  $('login-msg').textContent = '登录中…';
  const res = await api('/api/v1/auth/login', {method: 'POST', body: JSON.stringify({username: $('login-user').value, password: $('login-pass').value})});
  if (!res.ok) { $('login-msg').textContent = res.error.msg; return; }
  currentUser = res.data; localStorage.setItem('wb_demo_decided', '1');
  $('login-mask').classList.add('hidden'); applyRole();
};
$('register-btn').onclick = async () => {
  $('login-msg').textContent = '注册中…';
  const res = await api('/api/v1/auth/register', {method: 'POST', body: JSON.stringify({username: $('login-user').value, password: $('login-pass').value, role: $('register-role').value})});
  if (!res.ok) { $('login-msg').textContent = res.error.msg; return; }
  currentUser = res.data; localStorage.setItem('wb_demo_decided', '1');
  $('login-mask').classList.add('hidden'); applyRole();
};
$('guest-btn').onclick = async () => {
  await api('/api/v1/auth/guest', {method: 'POST'});
  currentUser = {role: 'cashier', user: 'guest'}; localStorage.setItem('wb_demo_decided', '1');
  $('login-mask').classList.add('hidden'); applyRole();
};
$('logout').onclick = async () => {
  await api('/api/v1/auth/logout', {method: 'POST'});
  currentUser = {role: 'cashier', user: 'guest'}; localStorage.removeItem('wb_demo_decided');
  applyRole(); $('login-mask').classList.remove('hidden');
};

/* ---------------- 标签页 ---------------- */
document.querySelectorAll('nav.tabs button').forEach(btn => {
  btn.onclick = () => {
    document.querySelectorAll('nav.tabs button').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
    btn.classList.add('active');
    $('tab-' + btn.dataset.tab).classList.add('active');
  };
});

/* ---------------- 模型调用 ---------------- */
function initCloud() {
  if (typeof WorkBuddyCloud === 'undefined') { $('result').textContent = '模型 SDK 未能加载。'; return; }
  cloud = WorkBuddyCloud.createWorkBuddyCloud({
    endpoint: '__ENDPOINT__',
    oauthRelayBaseUrl: '__OAUTH_RELAY__',
    publishableKey: '__PUBLISHABLE_KEY__'
  });
  cloud.llm.models.list().then(list => { models = list.filter(m => m.disabled !== true); }).catch(() => {});
}
async function ensureModels() {
  if (!models.length && cloud) models = (await cloud.llm.models.list()).filter(m => m.disabled !== true);
  return models.find(m => m.disabled !== true) || null;
}
async function generate(prompt, question, context) {
  const model = await ensureModels();
  if (!model) throw new Error('当前没有可用的演示模型。');
  let answer = '';
  for await (const chunk of cloud.llm.chat.completions.create({
    model: model.id,
    messages: [
      {role: 'system', content: prompt},
      {role: 'user', content: '资料：\n' + context + '\n问题：' + question}
    ],
    stream: true
  })) {
    const delta = chunk.choices[0] && chunk.choices[0].delta;
    if (delta && delta.content) answer += delta.content;
  }
  return answer;
}

/* ---------------- 权益核验 ---------------- */
$('submit').onclick = async () => {
  const out = $('result'); out.textContent = '正在核验…';
  try {
    const res = await api('/api/v1/rights/check', {method: 'POST', body: JSON.stringify({coupon_code: $('coupon').value, question: $('question').value})});
    if (!res.ok) { out.textContent = JSON.stringify(res, null, 2); return; }
    const d = res.data;
    if (d.decision === 'needs_llm') {
      out.textContent = '正在生成解释…';
      const answer = await generate(d.prompt, d.question, d.context);
      out.textContent = answer + '\n\n来源：' + (d.sources || []).join('、');
      return;
    }
    out.textContent = JSON.stringify(res, null, 2);
  } catch (e) { out.textContent = '请求失败：' + e.message; }
};

/* ---------------- 知识库 ---------------- */
function renderDocs(docs) {
  $('kb-list').innerHTML = docs.length ? docs.map(d => `
    <div class="kb-item"><h4>${esc(d.title)} <span class="tag">${esc(d.id)}</span></h4>
      <div class="meta">版本 ${esc(d.version)} · 来源 ${esc(d.source)} · 更新 ${esc(d.updated_at)}</div>
      <div class="meta">标签：${esc(d.tags)}</div><div class="body">${esc(d.content)}</div>
      <div class="row">${canEdit() ? `<button onclick="editDoc('${esc(d.id)}')">编辑</button><button onclick="delDoc('${esc(d.id)}')">删除</button>` : '<span class="muted">只读</span>'}</div>
    </div>`).join('') : '<p class="muted">没有匹配的条目。</p>';
}
async function loadDocs() {
  const res = await api('/api/v1/knowledge?q=' + encodeURIComponent($('kb-q').value));
  if (res.ok) renderDocs(res.data);
}
$('kb-search').onclick = loadDocs;
$('kb-new').onclick = () => {
  $('kb-form').classList.remove('hidden'); $('kb-form-title').textContent = '新增条目';
  ['kb-id','kb-title','kb-version','kb-source','kb-tags','kb-content'].forEach(id => $(id).value = '');
  $('kb-version').value = 'MVP'; $('kb-source').value = 'manual';
};
$('kb-cancel').onclick = () => $('kb-form').classList.add('hidden');
window.editDoc = async (id) => {
  const res = await api('/api/v1/knowledge');
  const d = res.data.find(x => x.id === id); if (!d) return;
  $('kb-form').classList.remove('hidden'); $('kb-form-title').textContent = '编辑 ' + id;
  $('kb-id').value = d.id; $('kb-title').value = d.title; $('kb-version').value = d.version;
  $('kb-source').value = d.source; $('kb-tags').value = d.tags; $('kb-content').value = d.content;
};
$('kb-save').onclick = async () => {
  const doc = {id: $('kb-id').value, title: $('kb-title').value, source: $('kb-source').value, version: $('kb-version').value, tags: $('kb-tags').value, content: $('kb-content').value};
  const res = await api('/api/v1/knowledge', {method: 'POST', body: JSON.stringify(doc)});
  if (!res.ok) { alert(res.error.msg); return; }
  $('kb-form').classList.add('hidden'); loadDocs();
};
window.delDoc = async (id) => {
  if (!confirm('删除条目 ' + id + '？')) return;
  const res = await api('/api/v1/knowledge/' + encodeURIComponent(id), {method: 'DELETE'});
  if (!res.ok) { alert(res.error.msg); return; }
  loadDocs();
};
$('kb-reset').onclick = async () => {
  if (!confirm('用仓库种子数据覆盖当前知识库？')) return;
  const res = await api('/api/v1/knowledge/reset', {method: 'POST'});
  if (!res.ok) { alert(res.error.msg); return; }
  loadDocs();
};

/* ---------------- 知识图谱 ---------------- */
function drawGraph() {
  const svg = $('graph'); svg.innerHTML = '';
  const ns = 'http://www.w3.org/2000/svg';
  const el = (tag, attrs) => { const n = document.createElementNS(ns, tag); for (const k in attrs) n.setAttribute(k, attrs[k]); return n; };
  const defs = el('defs'); const marker = el('marker', {id:'arrow', viewBox:'0 0 10 10', refX:'9', refY:'5', markerWidth:'6', markerHeight:'6', orient:'auto-start-reverse'});
  marker.appendChild(el('path', {d:'M 0 0 L 10 5 L 0 10 z', fill:'#9fb0a7'})); defs.appendChild(marker); svg.appendChild(defs);
  const groupOrder = ['coupon','rule','source','role','process','risk'];
  const cell = {}; groupOrder.forEach((g, i) => cell[g] = {x: 30 + (i % 3) * 360, y: 28 + Math.floor(i / 3) * 295});
  const pos = {};
  groupOrder.forEach(g => {
    const c = cell[g]; svg.appendChild(Object.assign(el('text', {x:c.x, y:c.y + 8, class:'group-title'}), {textContent: graphData.groups[g]}));
    graphData.nodes.filter(n => n.group === g).forEach((n, i) => {
      pos[n.id] = {x: c.x, y: c.y + 26 + i * 60};
    });
  });
  graphData.edges.forEach(e => {
    const s = pos[e.source], t = pos[e.target]; if (!s || !t) return;
    const sx = s.x + 210, sy = s.y + 23, tx = t.x, ty = t.y + 23;
    svg.appendChild(el('path', {d:`M ${sx} ${sy} C ${sx+55} ${sy}, ${tx-55} ${ty}, ${tx} ${ty}`, class:'edge', 'marker-end':'url(#arrow)'}));
    const label = el('text', {x:(sx+tx)/2, y:(sy+ty)/2 - 6, class:'edge-label'}); label.textContent = e.label; svg.appendChild(label);
  });
  graphData.nodes.forEach(n => {
    const p = pos[n.id]; const g = el('g', {class:'node group-' + n.group});
    g.appendChild(el('rect', {x:p.x, y:p.y, width:210, height:46}));
    const text = el('text', {x:p.x + 105, y:p.y + 28}); text.textContent = n.label; g.appendChild(text);
    g.onclick = () => $('graph-detail').innerHTML = `<h3>${esc(n.label)}</h3><p>${esc(n.detail)}</p><p class="muted">分组：${esc(graphData.groups[n.group])}</p>`;
    svg.appendChild(g);
  });
}
async function loadGraph() {
  const res = await api('/api/v1/graph'); if (!res.ok) return;
  graphData = res.data; drawGraph();
}

/* ---------------- Harness 评测台 ---------------- */
async function loadCases() {
  const res = await api('/api/v1/eval/cases');
  if (res.ok) $('eval-cases').value = JSON.stringify(res.data, null, 2);
}
$('eval-reset').onclick = loadCases;
$('eval-run').onclick = async () => {
  let cases;
  try { cases = JSON.parse($('eval-cases').value); } catch (e) { $('eval-summary').textContent = '用例不是合法 JSON：' + e.message; return; }
  if (!Array.isArray(cases)) { $('eval-summary').textContent = '用例必须是 JSON 数组。'; return; }
  $('eval-run').disabled = true; $('eval-summary').textContent = '运行中…'; $('eval-results').innerHTML = '';
  let pass = 0;
  for (const c of cases) {
    const row = document.createElement('div'); row.className = 'eval-row'; row.innerHTML = `<b>${esc(c.name)}</b><div class="muted">期望 ${esc(c.expect)}</div><div class="result">运行中…</div>`;
    $('eval-results').appendChild(row);
    try {
      const res = await api('/api/v1/rights/check', {method:'POST', body: JSON.stringify({coupon_code: c.coupon_code, question: c.question})});
      const d = res.ok ? res.data : {};
      let actual = d.decision || 'ERROR';
      let摘要 = d.message || '';
      if (d.decision === 'needs_llm') { actual = 'answered'; 摘要 = (await generate(d.prompt, d.question, d.context)).slice(0, 160) + '…'; }
      if (d.decision === 'handoff') { actual = d.reason; 摘要 = d.reason + '：' + (d.message || ''); }
      const ok = actual === c.expect; if (ok) pass++;
      row.className = 'eval-row ' + (ok ? 'pass' : 'fail');
      row.querySelector('.result').innerHTML = `实际 <b>${esc(actual)}</b> · ${ok ? '通过' : '未通过'}<div class="muted">${esc(摘要)}${d.sources ? ' · 来源 ' + esc(d.sources.join('、')) : ''}</div>`;
    } catch (e) { row.className = 'eval-row fail'; row.querySelector('.result').textContent = '失败：' + e.message; }
  }
  $('eval-summary').textContent = `完成：${pass}/${cases.length} 通过`;
  $('eval-run').disabled = false;
};

/* ---------------- 审计 ---------------- */
$('audit-load').onclick = async () => {
  const res = await api('/api/v1/audit');
  $('audit-result').textContent = res.ok ? JSON.stringify(res.data, null, 2) : JSON.stringify(res.error, null, 2);
};

/* ---------------- 启动 ---------------- */
initCloud();
initAuth();
loadDocs();
loadGraph();
loadCases();
