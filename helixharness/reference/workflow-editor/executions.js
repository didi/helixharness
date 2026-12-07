'use strict';
let executionData={runs:[]},executionLimit=6,executionSelected='',executionExpandedNodes=new Set([0]),executionTrash=false,executionRequest=null,executionRequestScope=null,pendingExecutionDelete=null;
let executionRepositoryFilter='',executionWorkflowFilter='';
const executionKey=run=>run.key||run.feature;
function executionWorkflowKey(run){
 const id=run.workflow_id,name=(run.workflow||'').trim();
 if(!run.plan_available||(id==='lite'&&(!name||name===id)))return '__unrecorded__';
 return id;
}
function executionWorkflowName(run){
 if(executionWorkflowKey(run)==='__unrecorded__')return '未记录工作流';
 const name=(run.workflow||'').trim(),id=run.workflow_id;
 if(name&&name!==id)return name;
 const profile=(model.workflow_directory?.profiles||[]).find(p=>p.id===id);
 return profile?.name||id||'未命名工作流';
}
let executionGuidanceHost='codex',executionGuidanceRequest=0,executionGuidanceCache=new Map();
const hostNames={codex:'Codex','claude-code':'Claude Code',cursor:'Cursor',qoder:'Qoder',opencode:'OpenCode',antigravity:'Antigravity CLI / App'};
const executionLabels={not_triggered:'未调用（不阻断）',completed:'已完成',in_progress:'进行中',failed:'执行失败',blocked:'受阻',pending:'待处理',unknown:'未知',awaiting_agent:'等待 Agent',passed:'通过',missing:'暂无记录',invalid:'记录不可用',archived:'已归档'};
const executionPhaseNames={propose:'需求确认',apply:'实现与验证',archive:'归档交付'};
const executionBadge=status=>`<span class="execution-badge execution-${Object.hasOwn(executionLabels,status)?status:'unknown'}">${esc(executionLabels[status]||'未知')}</span>`;
const executionTime=value=>value?new Date(value).toLocaleString('zh-CN',{hour12:false}):'未记录时间';
const automaticNodes=nodes=>nodes.filter(n=>n.trigger!=='manual');
const nodeDone=node=>['completed','passed'].includes(node.status);
const nodeArtifacts=node=>node.artifacts||[];
const runArtifacts=run=>[...new Map((run.nodes||[]).flatMap(nodeArtifacts).map(a=>[a.path,a])).values()];
const runPlugins=run=>(run.nodes||[]).filter(n=>n.kind==='plugin');
const checkLabel=check=>({pass:'检查通过',fail:'检查未通过',not_applicable:'无需检查',unknown:'检查未确认'}[check]||'检查未确认');
function artifactLabel(items){return items.length?`${items.filter(a=>a.availability==='present').length}/${items.length} 产物可用`:'未登记产物';}
function executionDirectory(item){
 return item?.directory?`<details class="run-directory"><summary>执行目录</summary><code>${esc(item.directory)}</code><button type="button" class="small" data-execution-path="${esc(item.directory)}">复制路径</button></details>`:'';
}
function executionHistory(items){
 return items.length?`<ol class="run-attempts">${items.map((item,i)=>`<li><span class="run-attempt-number">第 ${esc(item.attempt_number||i+1)} 次</span><div>${executionBadge(item.status)}<span class="muted tiny">${esc(executionTime(item.started_at))}${item.ended_at?' → '+esc(executionTime(item.ended_at)):''}</span>${item.check&&item.check!=='unknown'?'<p class="muted tiny">'+checkLabel(item.check)+' · '+artifactLabel(item.artifacts||[])+'</p>':''}${executionDirectory(item)}</div></li>`).join('')}</ol>`:'<p class="run-no-evidence">没有独立执行历史，当前状态来自阶段记录或工件。</p>';
}
function executionRunMarkup(run){
 const plugins=runPlugins(run),artifacts=runArtifacts(run),selected=executionSelected===executionKey(run);
 return `<button type="button" class="execution-run${selected?' selected':''}" data-execution-feature="${esc(executionKey(run))}" aria-pressed="${selected}"><span class="run-list-head"><strong>${esc(run.feature)}</strong><span class="run-list-dot dot-${esc(run.status)}" aria-hidden="true"></span></span><span class="run-list-status">${executionBadge(run.status)}${run.attention?'<span class="run-alert">需关注</span>':''}</span>${run.project?'<span class="run-list-project">代码库：'+esc(run.project)+'</span>':''}${run.branch?'<span class="run-list-project">分支：'+esc(run.branch)+'</span>':''}<span class="run-list-flow">${esc(executionWorkflowName(run))}${run.revision!==null?' · v'+esc(run.revision):''}</span><span class="run-list-foot"><span>自动插件 ${automaticNodes(plugins).filter(nodeDone).length}/${automaticNodes(plugins).length} · 手动 ${plugins.filter(p=>p.trigger==='manual').length}</span><span>产物 ${artifacts.filter(a=>a.availability==='present').length}/${artifacts.length}</span></span></button>`;
}
function executionNodeMarkup(node,index){
 const selected=executionExpandedNodes.has(index),arts=nodeArtifacts(node),attention=node.output_state==='invalid'||node.check==='fail'||(nodeDone(node)&&arts.some(a=>a.availability!=='present'));
 const icon=nodeDone(node)?'✓':['failed','blocked','invalid'].includes(node.status)?'!':['in_progress','awaiting_agent'].includes(node.status)?'◉':'○';
 return `<div class="run-node-wrap${node.kind==='plugin'?' plugin-wrap':''}"><button type="button" class="run-node${selected?' selected':''}${node.kind==='plugin'?' is-plugin':''}${attention?' has-warning':''}" data-execution-node="${index}" aria-expanded="${selected}" aria-controls="node-evidence-${index}"><span class="run-node-type">${node.kind==='plugin'?(node.trigger==='manual'?'✦ 手动插件':'✦ 自动插件'):node.kind==='stage'?'◇ 自定义节点':'核心步骤'}<span>${selected?'收起 −':'详情 ＋'}</span></span><span class="run-node-name"><span class="run-node-icon status-${esc(node.status)}" aria-hidden="true">${icon}</span><strong>${esc(node.node_name||node.name)}</strong></span><span class="run-node-state">${executionBadge(node.status)}${node.kind==='plugin'?'<span class="run-check check-'+esc(node.check||'unknown')+'">'+checkLabel(node.check)+'</span>':''}</span><span class="run-node-foot"><span class="${arts.some(a=>a.availability!=='present')?'run-artifact-warning':''}">▤ ${artifactLabel(arts)}</span><span>${node.attempts.length?'↻ '+node.attempts.length+' 次':''}</span></span></button>${selected?executionInspectorMarkup(node,index):''}</div>`;
}
function executionApplyMarkup(group,state){
 const core=group.filter(({node})=>node.kind==='core');
 if(!core.length)return group.map(({node,index})=>executionNodeMarkup(node,index)).join('');
 const artifacts=[...new Map(core.flatMap(({node})=>nodeArtifacts(node)).map(a=>[a.path,a])).values()];
 const failed=core.find(({node})=>['failed','blocked','invalid'].includes(node.status));
 const status=failed?failed.node.status:state;
 const summary=`<section class="apply-summary" aria-label="Apply 整体执行"><div class="apply-summary-title"><span>核心流程 · 整体执行</span>${executionBadge(status)}</div><h4>实现与验证</h4><p>代码实现、测试、评审与完成检查</p><div class="apply-summary-facts"><span>▤ ${artifactLabel(artifacts)}</span><span>${core.filter(({node})=>nodeDone(node)).length}/${core.length} 内部步骤完成</span></div><details class="apply-internals"><summary>查看内部步骤与证据 <span>${core.length} 项</span></summary><div class="apply-step-list">${core.map(({node,index})=>`<details class="apply-step"><summary><span>${esc(node.name)}</span>${executionBadge(node.status)}</summary>${executionInspectorMarkup(node,index)}</details>`).join('')}</div></details></section>`;
 let emitted=false;
 return group.map(({node,index})=>{if(node.kind!=='core')return executionNodeMarkup(node,index);if(emitted)return '';emitted=true;return summary;}).join('');
}
function renderExecutionDetail(run){
 const guidanceRequest=++executionGuidanceRequest;
 if(!run){$('executionDetail').innerHTML=`<div class="run-detail-empty"><span>◎</span><h2>${executionTrash?'回收站为空':'等待一条执行记录'}</h2><p>${executionTrash?'删除的记录会保留在这里，恢复后重新显示在需求列表。':'运行 Lite 需求后，阶段进度、插件结果和产物会自动汇总到这里。'}</p></div>`;return;}
 const nodes=run.nodes||[],plugins=runPlugins(run),artifacts=runArtifacts(run),checks=plugins.filter(n=>['pass','fail'].includes(n.check));
 executionExpandedNodes=new Set([...executionExpandedNodes].filter(index=>index<nodes.length));
 const focus=automaticNodes(nodes).find(n=>['failed','blocked','invalid','awaiting_agent','in_progress'].includes(n.status))||automaticNodes(nodes).find(n=>n.check==='fail'||n.output_state==='invalid');
 const stages=['propose','apply','archive'].map((phase,i)=>{
  const group=nodes.map((node,index)=>({node,index})).filter(({node})=>(node.phase||node.id?.split('.')[0])===phase);
  const state=(run.phases||[]).find(p=>p.id===phase)?.status||'missing';
  const contents=phase==='apply'?executionApplyMarkup(group,state):group.map(({node,index})=>executionNodeMarkup(node,index)).join('');
  return `<section class="run-stage"><header><span class="run-stage-number">0${i+1}</span><div><small>${phase.toUpperCase()}</small><h3>${executionPhaseNames[phase]}</h3></div><span class="run-stage-progress">${group.filter(({node})=>node.trigger!=='manual'&&nodeDone(node)).length}/${group.filter(({node})=>node.trigger!=='manual').length} 自动步骤</span></header><div class="run-stage-status">${executionBadge(state)}</div><div class="run-stage-nodes">${contents||'<p class="run-no-evidence">暂无节点记录</p>'}</div></section>`;
 }).join('');
 $('executionDetail').innerHTML=`<header class="run-detail-heading"><div><p class="run-overline">LOCAL EXECUTION / 本地执行</p><h2>${esc(run.feature)}</h2>${run.project?'<p>所属代码库：'+esc(run.project)+'</p>':''}${executionDirectory({directory:run.repo_root})}<p>${esc(executionWorkflowName(run))}${run.revision!==null?' · 冻结版本 '+esc(run.revision):''}</p>${!run.plan_available?'<p class="run-workflow-note">本条执行记录没有可用的流程快照，无法确认执行时使用的工作流；当前根据需求工件和阶段记录展示进度。</p>':''}</div><div class="run-detail-actions">${executionBadge(run.status)}<button type="button" id="executionRecordAction" data-record-action="${run.deleted?'restore':'delete'}">${run.deleted?'恢复记录':'删除记录'}</button></div></header><div class="run-signal"><span class="run-signal-dot"></span><div><strong>${run.attention?'有执行结果需要关注':focus?'当前停留 · '+esc(focus.name):run.status==='archived'?'需求已归档':'等待更多执行证据'}</strong><small>最近执行 ${esc(executionTime(run.updated_at))}</small></div></div><section id="executionGuidance" class="run-guidance" aria-live="polite"${run.status==='archived'?' hidden':''}><h3>下一步与执行建议</h3><p class="muted">正在核对阶段证据与插件依赖…</p></section><div class="run-facts"><div><strong>${automaticNodes(nodes).filter(nodeDone).length}<small> / ${automaticNodes(nodes).length}</small></strong><span>自动节点已完成</span></div><div><strong>${plugins.filter(n=>n.check==='pass').length}<small> / ${checks.length}</small></strong><span>有结论的插件检查通过</span></div><div><strong>${artifacts.filter(a=>a.availability==='present').length}<small> / ${artifacts.length}</small></strong><span>流程产物可用</span></div><div><strong>${plugins.reduce((sum,n)=>sum+n.attempts.length,0)}</strong><span>插件执行尝试</span></div></div><div class="run-topology-heading"><h3>流程全景</h3><span><span class="plugin-legend">✦ 插件</span> 点击节点展开产物与执行详情</span></div><div class="run-stage-grid">${stages}</div><details class="run-evidence-note"><summary>数据说明与阶段历史</summary><p>阶段完成、插件检查通过、产物可用分别展示。产物只核对文件或目录是否存在，不等同于内容验收。记录未独立采集的步骤显示暂无记录。</p>${(run.phases||[]).map(p=>'<h4>'+esc(executionPhaseNames[p.id]||p.id)+'</h4>'+executionHistory(p.attempts)).join('')}${run.warnings.length?'<p>'+run.warnings.map(esc).join('；')+'</p>':''}</details>`;
 loadExecutionGuidance(run,guidanceRequest);
}
function hasExecutionGuidance(run,g){
 return run.status!=='archived'||g.primary.kind!=='complete'||g.manual_plugins.some(p=>p.ready&&p.command);
}
function executionGuidanceMarkup(g){
 const label=mode=>mode==='auto'?'自动':'手动',status={not_triggered:'未调用',passed:'已有有效结果',failed:'上次失败',blocked:'调用受阻',unknown:'结果未确认',invalid:'记录不可验证',stale:'结果已失效',awaiting_agent:'等待当前 AI 完成',pending:'待处理'};
 const item=p=>`<li class="guidance-plugin"><div><strong>${esc(p.name)}</strong><span class="pill">${p.ready?(p.warnings?.length?'需会话确认':'阶段与输入就绪'):'暂不可执行'}</span></div><p class="muted tiny">当前配置：${label(p.trigger)} · ${esc(status[p.status]||p.status)}</p>${p.blockers.length?'<ul>'+p.blockers.map(b=>'<li>'+esc(b.message)+(b.detail?'<details><summary>查看详细原因</summary><p>'+esc(b.detail)+'</p></details>':'')+'</li>').join('')+'</ul>':''}${(p.warnings||[]).map(w=>'<p>'+esc(w)+'</p>').join('')}${p.dependency_check?'<p class="muted tiny">'+esc(p.dependency_check.message)+'</p>':''}<p>建议：${label(p.suggestion.recommended)}触发${p.suggestion.change_suggested?'（仅建议修改后续配置）':''}</p><p class="muted tiny">${p.suggestion.reasons.map(esc).join(' ')}</p></li>`;
 return `<div class="guidance-heading"><h3>下一步与执行建议</h3><label>执行宿主<select id="guidanceHost">${Object.entries(hostNames).map(([id,name])=>`<option value="${id}" ${g.host===id?'selected':''}>${name}</option>`).join('')}</select></label></div><h4>${esc(g.primary.label)}</h4><p>${esc(g.primary.reason)}</p>${g.primary.command?'<code class="guidance-command">'+esc(g.primary.command)+'</code>':''}<h4>可选手动插件</h4>${g.manual_plugins.length?'<ul class="guidance-plugins">'+g.manual_plugins.map(item).join('')+'</ul>':'<p class="muted">此需求没有配置手动插件。</p>'}${g.automatic_plugins.length?'<details><summary>自动插件与触发建议（'+g.automatic_plugins.length+'）</summary><ul class="guidance-plugins">'+g.automatic_plugins.map(item).join('')+'</ul></details>':''}<p class="field-help">${esc(g.notice)} 手动调用入口在下方对应插件的执行详情中。</p>`;
}
async function loadExecutionGuidance(run,request){
 const project=run.repo_root||model.repo_root,host=executionGuidanceHost,key=JSON.stringify([project,run.feature,host]);
 try{
  let pending=executionGuidanceCache.get(key);
  if(!pending){pending=api('next-steps',{repo_root:project,feature:run.feature,host,all_projects:executionData.scope==='all'});executionGuidanceCache.set(key,pending);}
  const g=await pending;
  if(request!==executionGuidanceRequest||executionSelected!==executionKey(run))return;
  $('executionGuidance').hidden=!hasExecutionGuidance(run,g);
  if($('executionGuidance').hidden){$('executionGuidance').innerHTML='';return;}
  $('executionGuidance').innerHTML=executionGuidanceMarkup(g);
  $('guidanceHost').onchange=()=>{executionGuidanceHost=$('guidanceHost').value;executionGuidanceCache.delete(JSON.stringify([project,run.feature,executionGuidanceHost]));renderExecutionDetail(run);};
 }catch(error){executionGuidanceCache.delete(key);if(request===executionGuidanceRequest&&executionSelected===executionKey(run))$('executionGuidance').innerHTML='<h3>下一步与执行建议</h3><p>暂时无法读取建议，请刷新记录重试。已有执行结果不受影响。</p>';}
}
function manualInvocationMarkup(node,index){
 if(node.trigger!=='manual')return '';
 const commands=Object.entries(node.manual_invocations||{});
 return `<div class="section"><h4>手动调用</h4><p class="field-help">不调用不会阻断流程。将指令发给对应 AI 会话，调用时检查前置依赖；复制本身不会执行。</p>${commands.length?commands.map(([host,command])=>`<details><summary>${hostNames[host]||esc(host)} 调用指令</summary><pre class="mono">${esc(command)}</pre><button type="button" data-manual-copy="${index}" data-manual-host="${host}">复制调用指令</button>${node.attempts.length?`<button type="button" data-manual-copy="${index}" data-manual-host="${host}" data-manual-retry="true">复制重新执行指令</button>`:''}</details>`).join(''):'<p class="muted">需求已归档，此归档前插件不能再运行。</p>'}</div>`;
}
function executionInspectorMarkup(node,index){
 const arts=nodeArtifacts(node),execution=node.execution_status==='completed'?'已完成':node.execution_status==='error'?'执行异常':executionLabels[node.status]||'未知';
 const last=node.attempts.at(-1),location=node.kind==='plugin'?`<div class="run-node-location"><p>执行位置：${esc(node.position||node.slot||'未记录')}</p><p>配置节点：${esc(node.node_name||node.name)}</p><p>插件：${esc(node.name)}</p><p>已记录 ${node.attempts.length} 次尝试${last?' · 最近第 '+esc(last.attempt_number||node.attempts.length)+' 次':''}</p>${executionDirectory(last)}</div>`:'';
 return `<section id="node-evidence-${index}" class="node-evidence" aria-label="${esc(node.name)}的执行详情"><div class="node-result"><span>执行 <strong>${esc(execution)}</strong></span><span>检查 <strong class="check-${esc(node.check||'unknown')}">${node.kind==='plugin'?checkLabel(node.check):'见阶段记录'}</strong></span></div>${location}${manualInvocationMarkup(node,index)}${node.output_state==='invalid'?'<p class="run-output-error">输出记录缺失或与执行收据不一致，检查与产物暂不可确认。</p>':''}<div class="node-artifacts-title">对应产物 <span>${artifactLabel(arts)}</span></div>${arts.length?'<ul class="node-artifacts">'+arts.map(a=>`<li><div><strong>▤ ${esc(a.name||'未命名产物')}</strong><span class="artifact-${esc(a.availability)}">${{present:'可用',missing:nodeDone(node)?'缺失':'未生成',unavailable:'未核查'}[a.availability]||'未核查'}</span></div><details><summary>查看路径</summary><code>${esc(a.path)}</code></details></li>`).join('')+'</ul>':'<p class="run-no-evidence">暂无登记产物</p>'}<details class="run-node-history"><summary>执行历史 · ${node.attempts.length} 条</summary>${executionHistory(node.attempts)}</details><p class="node-evidence-note">产物可用性仅核对存在情况，不代替内容验收。</p></section>`;
}
function filteredExecutionRuns(){const q=$('executionSearch').value.trim().toLowerCase(),status=$('executionStatus').value||'all';return (executionData.runs||[]).filter(run=>!!run.deleted===executionTrash&&(!executionRepositoryFilter||run.repository_id===executionRepositoryFilter)&&(!executionWorkflowFilter||executionWorkflowKey(run)===executionWorkflowFilter)&&(!q||(run.feature+' '+executionWorkflowName(run)+' '+(run.project||'')).toLowerCase().includes(q))&&(status==='all'||(status==='attention'?run.attention:run.status===status)));}
function renderExecutions(){
 const runs=filteredExecutionRuns();
 const visible=runs.slice(0,executionLimit);
 if(!visible.some(run=>executionKey(run)===executionSelected)){executionSelected=visible.length?executionKey(visible[0]):'';executionExpandedNodes=new Set([0]);}
 $('executionScope').textContent='全部项目 · '+(executionData.repositories||[]).length+' 个代码库 · 本机执行记录';
 $('executionMetrics').innerHTML=[['需求记录',runs.length],['进行中',runs.filter(r=>r.status==='in_progress').length],['已归档',runs.filter(r=>r.status==='archived').length],['需关注',runs.filter(r=>r.attention||['failed','blocked'].includes(r.status)).length]].map(([label,count])=>`<div><span>${label}</span><strong>${count}</strong></div>`).join('');
 const warnings=[...new Set(executionData.warnings||[])];
 $('executionNotice').innerHTML=(executionData.hint?'<p>'+esc(executionData.hint)+'</p>':'')+(warnings.length?`<details><summary>有 ${warnings.length} 条执行记录提示，展开查看</summary><ul>${warnings.map(w=>'<li>'+esc(w)+'</li>').join('')}</ul></details>`:'');
 $('executionRuns').innerHTML=visible.length?visible.map(executionRunMarkup).join(''):'<div class="run-list-empty">暂无匹配记录</div>';
 $('executionRunCount').textContent=runs.length;const trashCount=(executionData.runs||[]).filter(r=>r.deleted).length;$('executionTrashToggle').textContent=executionTrash?'← 返回需求记录':`回收站（${trashCount}）`;$('executionTrashToggle').setAttribute('aria-pressed',String(executionTrash));
 $('executionPage').textContent=`已显示 ${visible.length} / ${runs.length} 条`;$('executionNext').hidden=visible.length>=runs.length;$('executionNext').textContent=`展示更多（${Math.min(6,runs.length-visible.length)} 条）`;$('executionPager').hidden=false;
 renderExecutionDetail(visible.find(run=>executionKey(run)===executionSelected));
}
async function refreshExecutions(){
 if(executionRequest){if(executionRequestScope===model.repo_root)return executionRequest;await executionRequest.catch(()=>{});return refreshExecutions();}
 const project=model.repo_root;
 executionRequestScope=project;
 $('refreshExecutions').disabled=true;$('executionNotice').textContent='正在读取本地执行记录…';
 executionRequest=(async()=>{
  try{const data=await api('executions-all');if(project!==model.repo_root)return;executionData=data;executionGuidanceCache.clear();renderExecutionFilters();renderExecutions();}
  catch(error){$('executionNotice').textContent='执行记录读取失败，请重新连接后刷新。';throw error;}
  finally{$('refreshExecutions').disabled=false;}
 })();
 try{return await executionRequest;}finally{executionRequest=null;}
}
async function changeExecutionRecord(feature,repoRoot,deleted){
 if(executionRequest)await executionRequest;
 const result=await api('execution-record',{feature,repo_root:repoRoot,deleted,all_projects:executionData.scope==='all'});
 const entry=executionData.runs.find(r=>r.feature===result.feature&&(r.repo_root||executionData.repo_root)===result.repo_root);if(entry){entry.deleted=result.deleted;renderExecutions();}
 return result;
}
$('executionsNav').onclick=()=>run(async()=>{executionRepositoryFilter='';executionWorkflowFilter='';renderExecutionFilters();await showView('executions');});
$('refreshExecutions').onclick=()=>refreshExecutions().catch(error=>message(error.message,true));
$('executionSearch').oninput=$('executionStatus').onchange=()=>{executionLimit=6;renderExecutions();};
$('executionNext').onclick=()=>{executionLimit+=6;renderExecutions();};
$('executionRuns').onclick=event=>{const button=event.target.closest('[data-execution-feature]');if(button){executionSelected=button.dataset.executionFeature;executionExpandedNodes=new Set([0]);renderExecutions();}};
$('executionDetail').onclick=event=>{
 const button=event.target.closest('[data-execution-node]');if(!button)return;
 const index=Number(button.dataset.executionNode),entry=(executionData.runs||[]).find(run=>executionKey(run)===executionSelected),node=entry?.nodes[index];
 if(!node)return;
 const expanded=!executionExpandedNodes.has(index);
 if(expanded)executionExpandedNodes.add(index);else executionExpandedNodes.delete(index);
 // Update only this card so other cards and nested disclosures retain their state.
 if(!button.nextElementSibling)button.insertAdjacentHTML('afterend',executionInspectorMarkup(node,index));
 button.nextElementSibling.hidden=!expanded;
 button.classList.toggle('selected',expanded);button.setAttribute('aria-expanded',String(expanded));
 button.querySelector('.run-node-type > span').textContent=expanded?'收起 −':'详情 ＋';
};

$('executionTrashToggle').onclick=()=>{executionTrash=!executionTrash;executionLimit=6;executionSelected='';executionExpandedNodes=new Set([0]);renderExecutions();};
$('confirmDeleteExecution').onclick=()=>run(async()=>{
 if(!pendingExecutionDelete)return;
 await changeExecutionRecord(pendingExecutionDelete.feature,pendingExecutionDelete.repo_root,true);
 $('deleteExecutionDialog').close();pendingExecutionDelete=null;message('记录已移入回收站，可随时恢复。');
},'deleteExecutionError');
const executionNodeClick=$('executionDetail').onclick;
$('executionDetail').onclick=event=>{
 const copy=event.target.closest('[data-execution-path]');
 if(copy?.dataset.executionPath!==undefined){run(async()=>{try{await navigator.clipboard.writeText(copy.dataset.executionPath);}catch{throw Error('无法访问剪贴板，请选中目录路径手动复制。');}copy.textContent='已复制';message('执行目录已复制。');});return;}
 const manual=event.target.closest('[data-manual-copy]');
 if(manual?.dataset.manualCopy!==undefined){run(async()=>{const entry=(executionData.runs||[]).find(r=>executionKey(r)===executionSelected),node=entry?.nodes[Number(manual.dataset.manualCopy)],base=node?.manual_invocations?.[manual.dataset.manualHost],command=base?base+(manual.dataset.manualRetry?' --retry':''):null;if(!command)throw Error('调用指令已变化，请刷新记录。');await navigator.clipboard.writeText('请执行以下 HelixHarness 手动插件调用。若返回 execute_skill，读取 request_file，按冻结入口、输入和输出协议完成执行并提交结果；依赖不足时说明缺口，不自动补跑其他插件。不要将手动插件未通过当作主流程阻断。\n'+command);message('已复制，请发送到对应 AI 会话执行。');});return;}
 const action=event.target.closest('[data-record-action]');
 if(!action?.dataset.recordAction){executionNodeClick(event);return;}
 const entry=(executionData.runs||[]).find(r=>executionKey(r)===executionSelected);if(!entry)return;
 if(action.dataset.recordAction==='restore'){run(async()=>{await changeExecutionRecord(entry.feature,entry.repo_root||executionData.repo_root,false);message('记录已恢复到需求列表。');});return;}
 pendingExecutionDelete={feature:entry.feature,repo_root:entry.repo_root||executionData.repo_root};
 $('deleteExecutionName').textContent=(entry.project?entry.project+' / ':'')+entry.feature;localError('deleteExecutionError','');$('deleteExecutionDialog').showModal();
};

function renderExecutionFilters(){
 const repositories=executionData.repositories||[];
 const single=repositories.length===1;
 $('executionRepository').hidden=single;
 $('executionRepositoryName').hidden=!single;
 $('executionRepositoryName').textContent=single?'代码库：'+repositories[0].name:'';
 $('executionRepositoryName').title=single?repositories[0].name:'';
 if(single||!repositories.some(r=>r.id===executionRepositoryFilter))executionRepositoryFilter='';
 const workflows=new Map();
 for(const record of executionData.runs||[]){
  const key=executionWorkflowKey(record);
  if(key&&!workflows.has(key))workflows.set(key,executionWorkflowName(record));
 }
 // A workflow's "view executions" link may target a workflow with no runs yet.
 const selected=(model.workflow_directory?.profiles||[]).find(p=>p.id===executionWorkflowFilter);
 if(selected&&!workflows.has(selected.id))workflows.set(selected.id,selected.name);
 $('executionRepository').innerHTML='<option value="">全部代码库</option>'+repositories.map(r=>`<option value="${esc(r.id)}">${esc(r.name)}</option>`).join('');
 $('executionWorkflow').innerHTML='<option value="">全部工作流</option>'+[...workflows].map(([id,name])=>`<option value="${esc(id)}">${esc(name)}</option>`).join('');
 $('executionRepository').value=executionRepositoryFilter;
 $('executionWorkflow').value=executionWorkflowFilter;
}
$('executionRepository').onchange=$('executionWorkflow').onchange=()=>{
 executionRepositoryFilter=$('executionRepository').value;
 executionWorkflowFilter=$('executionWorkflow').value;
 executionLimit=6;executionSelected='';executionExpandedNodes=new Set([0]);renderExecutions();
};
