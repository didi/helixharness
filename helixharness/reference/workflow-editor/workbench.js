'use strict';

let workbenchJob = null;
let workbenchDocKey = '';
let workbenchQuestionKey = '';
let workbenchRefresh = false;
let workbenchRepoKey = '';
const workbenchLabels = {
  draft: '待生成方案', review_propose: '待审阅方案', review_apply: '待验收',
  archived: '已归档', blocked: '等待处理'
};
const workbenchDocumentNames = { 'spec.md': '需求说明', 'tasks.md': '实施任务', 'verify-report.md': '验证报告' };

function workbenchError(text) {
  const error = $('workbenchError');
  error.textContent = text;
  error.hidden = !text;
}

function wbElement(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

function markdownInline(parent, source) {
  const pattern = /(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\(https?:\/\/[^\s)]+\))/g;
  let end = 0;
  for (const match of source.matchAll(pattern)) {
    parent.append(source.slice(end, match.index));
    const token = match[0];
    if (token.startsWith('`')) parent.append(wbElement('code', token.slice(1, -1)));
    else if (token.startsWith('**')) parent.append(wbElement('strong', token.slice(2, -2)));
    else {
      const close = token.lastIndexOf('](');
      const link = wbElement('a', token.slice(1, close));
      link.href = token.slice(close + 2, -1);
      link.target = '_blank';
      link.rel = 'noreferrer noopener';
      parent.append(link);
    }
    end = match.index + token.length;
  }
  parent.append(source.slice(end));
}

function workbenchMarkdown(target, source) {
  target.replaceChildren();
  const lines = source.replace(/\r\n?/g, '\n').split('\n');
  const splitRow = row => row.trim().replace(/^\||\|$/g, '').split('|').map(cell => cell.trim());
  let index = 0;
  while (index < lines.length) {
    const line = lines[index++];
    if (!line.trim()) continue;
    const heading = /^(#{1,6})\s+(.+)$/.exec(line);
    const bullet = /^(\s*[-*+] |\s*\d+\. )/.exec(line);
    if (line.startsWith('```')) {
      const contents = [];
      while (index < lines.length && !lines[index].startsWith('```')) contents.push(lines[index++]);
      if (index < lines.length) index++;
      const block = wbElement('pre');
      block.append(wbElement('code', contents.join('\n')));
      target.append(block);
    } else if (heading) {
      const node = wbElement('h' + Math.min(heading[1].length + 1, 6));
      markdownInline(node, heading[2]);
      target.append(node);
    } else if (line.includes('|') && /^\s*\|?\s*:?-{3,}/.test(lines[index] || '') && lines[index].includes('|')) {
      index++;
      const table = wbElement('table');
      const header = table.createTHead().insertRow();
      splitRow(line).forEach(value => {
        const cell = wbElement('th');
        cell.scope = 'col';
        markdownInline(cell, value);
        header.append(cell);
      });
      const body = table.createTBody();
      while (index < lines.length && lines[index].includes('|') && lines[index].trim()) {
        const row = body.insertRow();
        splitRow(lines[index++]).forEach(value => markdownInline(row.insertCell(), value));
      }
      const wrapper = wbElement('div');
      wrapper.className = 'workbench-table';
      wrapper.append(table);
      target.append(wrapper);
    } else if (bullet) {
      const ordered = /\d/.test(bullet[0]);
      const list = wbElement(ordered ? 'ol' : 'ul');
      const marker = ordered ? /^\s*\d+\. / : /^\s*[-*+] /;
      let item = line;
      while (item !== undefined) {
        const element = wbElement('li');
        markdownInline(element, item.replace(marker, '').replace(/^\[ \] /, '☐ ').replace(/^\[[xX]\] /, '☑ '));
        list.append(element);
        item = marker.test(lines[index] || '') ? lines[index++] : undefined;
      }
      target.append(list);
    } else {
      const paragraph = wbElement(line.startsWith('> ') ? 'blockquote' : 'p');
      markdownInline(paragraph, line.replace(/^> /, ''));
      target.append(paragraph);
    }
  }
}

function renderWorkbenchRepos(repos) {
  const key = JSON.stringify(repos);
  if (key === workbenchRepoKey) return;
  workbenchRepoKey = key;
  const list = $('workbenchRepos');
  list.replaceChildren();
  repos.forEach(repo => {
    const label = wbElement('label');
    const input = wbElement('input');
    input.type = 'checkbox';
    input.name = 'repositories';
    input.value = repo.key;
    input.disabled = !repo.initialized;
    input.checked = repo.initialized;
    label.append(input, wbElement('span', repo.key), wbElement('code', repo.base.slice(0, 8)));
    if (!repo.initialized) label.append(wbElement('small', '待初始化'));
    list.append(label);
  });
}

function renderWorkbenchQuestion(question) {
  const key = question ? JSON.stringify(question) : '';
  if (key === workbenchQuestionKey) return;
  workbenchQuestionKey = key;
  const form = $('workbenchQuestion');
  const fields = $('workbenchQuestionFields');
  fields.replaceChildren();
  form.hidden = !question;
  if (!question) return;
  question.questions.forEach(questionItem => {
    const label = wbElement('label', questionItem.question || questionItem.header);
    const input = wbElement('input');
    input.name = questionItem.id;
    input.required = true;
    if (questionItem.options?.length) {
      const options = wbElement('datalist');
      options.id = 'workbench-option-' + fields.children.length;
      input.setAttribute('list', options.id);
      questionItem.options.forEach(item => {
        const option = wbElement('option');
        option.value = item.label;
        option.label = item.description || '';
        options.append(option);
      });
      label.append(input, options);
    } else label.append(input);
    fields.append(label);
  });
}

async function openWorkbenchDocument() {
  const item = workbenchJob.documents[$('workbenchDocuments').value];
  const target = $('workbenchMarkdown');
  if (!item) return;
  const key = JSON.stringify([workbenchJob.id, item]);
  workbenchDocKey = key;
  target.replaceChildren(wbElement('p', '正在读取文档…'));
  try {
    const result = await api('workbench/document', {id: workbenchJob.id, ...item});
    if (workbenchDocKey === key) workbenchMarkdown(target, result.markdown);
  } catch (error) {
    if (workbenchDocKey === key) {
      workbenchDocKey = '';
      target.replaceChildren(wbElement('p', error.message));
    }
  }
}

function renderWorkbench(value) {
  workbenchJob = value.job || null;
  $('workbenchTitle').textContent = workbenchJob ? '当前需求' : '发起需求';
  $('workbenchProject').textContent = model.repo_root || '';
  $('workbenchUnavailable').hidden = value.available;
  $('workbenchStart').hidden = !value.available || !!workbenchJob;
  $('workbenchCurrent').hidden = !workbenchJob;
  if (!workbenchJob) {
    if (value.available) renderWorkbenchRepos(value.repos);
    return;
  }

  const job = workbenchJob;
  const runningLabel = job.prepared ? ({propose:'正在生成方案', apply:'正在实现与验证', archive:'正在归档'})[job.stage] : '正在准备分支';
  $('workbenchStatus').textContent = job.question ? '等待确认' : job.running ? runningLabel || '执行中' :
    workbenchLabels[job.state] || '执行已中断';
  $('workbenchSource').textContent = job.feature + ' · ' + job.source;
  const phases = ['准备分支', '方案审阅', '实现与验证', '归档'];
  const active = job.state === 'archived' ? phases.length : !job.prepared ? 0 :
    job.stage === 'archive' ? 3 : job.stage === 'apply' ? 2 : 1;
  $('workbenchStages').replaceChildren(...phases.map((name, index) => {
    const item = wbElement('li', name);
    item.dataset.state = index < active ? 'done' : index === active ? 'current' : 'pending';
    if (index === active) item.setAttribute('aria-current', 'step');
    return item;
  }));
  $('workbenchBranches').replaceChildren(...job.repos.map(repo => {
    const row = wbElement('li');
    row.append(wbElement('strong', repo.key), wbElement('code', job.branch + ' · ' + repo.base.slice(0, 8)));
    return row;
  }));
  renderWorkbenchQuestion(job.question);
  const action = job.running ? '' : ({review_propose:'apply', review_apply:'archive', archived:'new',
    blocked:'continue', running:'continue'})[job.state];
  $('workbenchReview').hidden = !action;
  $('workbenchNext').dataset.action = action || '';
  $('workbenchNext').textContent = workbenchStageButtons[action] || ({new:'发起新需求', continue:'继续当前步骤'})[action] || '';
  $('workbenchRevise').hidden = action !== 'apply';
  $('workbenchFeedbackLabel').hidden = !['apply', 'continue'].includes(action);
  $('workbenchFeedback').placeholder = action === 'continue' ? '填写补充信息（可选）' : '填写需要修改的地方';
  $('workbenchAgent').hidden = !job.message;
  $('workbenchAgentText').textContent = job.message;
  workbenchError(job.error);

  const picker = $('workbenchDocuments');
  const previous = JSON.stringify([...picker.options].map(option => option.dataset.key));
  const keys = job.documents.map(item => JSON.stringify([job.id, item]));
  $('workbenchDocumentPicker').hidden = !keys.length;
  if (!keys.length) {
    workbenchDocKey = '';
    picker.replaceChildren();
    $('workbenchMarkdown').replaceChildren(wbElement('p', '本阶段生成文档后将在此显示。'));
  } else if (previous !== JSON.stringify(keys)) {
    const previousItem = picker.selectedOptions[0]?.textContent;
    picker.replaceChildren(...job.documents.map((item, index) => {
      const name = (item.repo === 'workspace' ? '协调仓' : item.repo) + ' · ' + workbenchDocumentNames[item.name];
      const option = new Option(name, index);
      option.dataset.key = keys[index];
      return option;
    }));
    const preferred = [...picker.options].find(option => job.state === 'review_apply' && option.textContent.endsWith('验证报告')) ||
      [...picker.options].find(option => option.textContent === previousItem);
    if (preferred) picker.value = preferred.value;
    void openWorkbenchDocument();
  }
}

async function refreshWorkbench() {
  if (workbenchRefresh) return;
  workbenchRefresh = true;
  try {
    renderWorkbench(model.scope === 'global' ? {available:false} : await api('workbench'));
  } finally {
    workbenchRefresh = false;
  }
}

$('workbenchNav').onclick = () => run(() => showView('workbench'));
$('workbenchHistory').onclick = () => $('executionsNav').click();
$('workbenchDocuments').onchange = () => void openWorkbenchDocument();
function showWorkbenchSource(source) {
  $('workbenchTextLabel').hidden = source !== 'text';
  $('workbenchFileLabel').hidden = source !== 'file';
  $('workbenchFeishuLabel').hidden = source !== 'feishu';
  $('workbenchDescription').required = source === 'text';
  $('workbenchFile').required = source === 'file';
  $('workbenchFeishu').required = source === 'feishu';
}
$('workbenchStart').onchange = event => {
  if (event.target.name === 'workbench-source') showWorkbenchSource(event.target.value);
};
$('workbenchStart').onsubmit = event => {
  event.preventDefault();
  void run(async () => {
    const form = event.currentTarget || $('workbenchStart');
    const data = new FormData(form);
    const source = data.get('workbench-source');
    const file = source === 'file' ? $('workbenchFile').files[0] : null;
    if (file && (!file.name.toLowerCase().endsWith('.md') || file.size > 128 * 1024)) throw Error('请上传 128 KiB 以内的 .md 文件。');
    const input = source === 'feishu' ? {feishu_url: $('workbenchFeishu').value.trim()} : {
      description: file ? new TextDecoder('utf-8', {fatal:true}).decode(await file.arrayBuffer()) : $('workbenchDescription').value,
      filename: file?.name || null
    };
    const submit = form.querySelector('button[type="submit"]');
    const label = submit.textContent;
    if (source === 'feishu') submit.textContent = '正在导入飞书文档…';
    try {
      renderWorkbench(await api('workbench/create', {
        feature: $('workbenchFeature').value, ...input,
        repositories: data.getAll('repositories')
      }, source === 'feishu' ? 100000 : undefined));
    } finally {
      submit.textContent = label;
    }
  }, 'workbenchError');
};
function sendWorkbenchAction(action, details = {}) {
  return run(async () => {
    const job = workbenchJob;
    renderWorkbench(await api('workbench/action', {id:job.id, action, review_digest:job.review_digest, ...details}));
    $('workbenchFeedback').value = '';
    if (action === 'new') {
      $('workbenchStart').reset();
      showWorkbenchSource('text');
      workbenchRepoKey = '';
      await refreshWorkbench();
    }
  }, 'workbenchError');
}
$('workbenchNext').onclick = event => {
  const action = event.currentTarget.dataset.action;
  if (action) void sendWorkbenchAction(action, action === 'continue' ? {feedback:$('workbenchFeedback').value} : {});
};
$('workbenchReview').onsubmit = event => {
  event.preventDefault();
  if (!$('workbenchRevise').hidden) void sendWorkbenchAction('revise', {feedback:$('workbenchFeedback').value});
};
$('workbenchQuestion').onsubmit = event => {
  event.preventDefault();
  void sendWorkbenchAction('answer', {request_id:workbenchJob.question.id, answers:Object.fromEntries(new FormData(event.currentTarget))});
};
setInterval(() => {
  if (currentView === 'workbench' && workbenchJob?.running && !busy) {
    void refreshWorkbench().catch(error => workbenchError(error.message));
  }
}, 2000);
