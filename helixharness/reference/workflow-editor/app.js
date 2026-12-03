'use strict';
const $=id=>document.getElementById(id),clone=x=>JSON.parse(JSON.stringify(x)),esc=x=>String(x??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const launchParams=new URLSearchParams(location.hash.slice(1)),initialProject=launchParams.get('project');
const editorHome=launchParams.get('home')||sessionStorage.getItem('helixharness-editor-home')||'';
if(editorHome)sessionStorage.setItem?.('helixharness-editor-home',editorHome);
const editorView=sessionStorage.getItem('helixharness-editor-view')||('view-'+Date.now().toString(36)+Math.random().toString(36).slice(2));
sessionStorage.setItem?.('helixharness-editor-view',editorView);
const token=launchParams.get('token')||sessionStorage.getItem('helixharness-local-token')||globalThis.localStorage?.getItem('helixharness-local-token');
if(token){sessionStorage.setItem('helixharness-local-token',token);globalThis.localStorage?.setItem('helixharness-local-token',token);}
history.replaceState(null,'',location.pathname);
const empty=()=>({schema_version:1,plugins:[],bindings:[],stages:[],overrides:{}}),object=()=>({type:'object',properties:{},additionalProperties:false});
const names={'propose':'需求确认','apply.implementation':'TDD 实现','apply.final_tests':'最终测试','apply.review':'独立评审','apply.finalize':'验证报告与完成检查','archive':'归档'};
const stagePositions={'before:propose':'需求确认前','after:propose':'需求确认后','before:apply.implementation':'实现与验证前','after:apply.finalize':'实现与验证后','before:archive':'归档前','after:archive':'归档后'};
const contexts={feature:['当前需求名称','string'],spec:['当前需求规格','string'],tasks:['任务清单','string'],code:['当前仓库代码变更','string'],verify_report:['验证报告（verify-report.md）','string'],environment:['本地环境材料','object'],manual_results:['人工验收证据','array']};
let model={},draft=empty(),effective=null,selected=null,editor=null,editorDirty=false,dirty=false,busy=false,pickMode='skill',pickId='',returnPicker=false,jsonDirty=false;
let currentView='flow',pendingAddition=null,editingWorkflow=false,pickStagePosition=null,inputEditingKey=null;
const editingSteps=()=>pendingAddition?.steps||steps();
const uid=prefix=>prefix+crypto.getRandomValues(new Uint32Array(2)).join('-');
const stepName=s=>s.name||names[s.id]||s.id;
const closedStages=new Set();
const steps=()=>effective?.bundle.workflow.steps||[];
function skillPresentation(p,registrations=model.registrations){const source=p?.source?.kind==='local'?registrations?.[p.source.ref]:null;return source?.name?{...p,name:source.name,description:source.description||''}:p;}
const plugin=id=>skillPresentation(effective?.bundle.plugins.find(p=>p.id===id)||model.base_bundle?.plugins.find(p=>p.id===id));
const binding=id=>effective?.bundle.bindings.find(b=>b.id===id)||model.base_bundle?.bindings.find(b=>b.id===id);
let messageTimer=null;
function clearMessage(){if(messageTimer!==null)clearTimeout(messageTimer);messageTimer=null;$('message').hidden=true;$('messageText').textContent='';}
function message(text,error=false){clearMessage();if(!text)return;$('messageText').textContent=text;$('message').className=error?'error':'';$('message').setAttribute('role',error?'alert':'status');$('message').setAttribute('aria-live',error?'assertive':'polite');$('message').hidden=false;if(error)$('message').scrollIntoView?.({block:'center'});else messageTimer=setTimeout(clearMessage,5000);}
$('messageDismiss').onclick=clearMessage;
function localError(id,text){if(id==='editorError'&&text&&$('editorAdvanced'))$('editorAdvanced').open=true;const el=$(id);if(el){el.textContent=text;el.hidden=!text;if(text)el.scrollIntoView?.({block:'center'});}else message(text,true);}
function connectionProblem(expired=false){$('connectionError').hidden=false;$('connectionTitle').textContent=expired?'这个页面的连接凭证已失效':'暂时无法连接本地配置服务';$('connectionHelp').textContent=expired?'请重新执行 /helix:config --workflow，并使用新打开的页面。':'请点击「重新连接」。若后台服务已关闭，请重新执行 /helix:config --workflow。当前页面的草稿仍保留；若刚才正在保存，重连后请先核对保存结果。';$('retryConnection').hidden=expired;}
async function api(path,body,timeout=15000){let response,value;const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),timeout);try{response=await fetch('/api/'+path,{signal:controller.signal,method:body===undefined?'GET':'POST',headers:{'X-HelixHarness-Token':token||'','X-HelixHarness-View':editorView,...(editorHome?{'X-HelixHarness-Home':editorHome}:{}),'Content-Type':'application/json'},...(body===undefined?{}:{body:JSON.stringify({draft_id:model.draft_id,state_revision:model.state_revision,...body})})});value=await response.json();}catch(e){connectionProblem();throw Error('本地服务连接失败，请按上方提示恢复连接。');}finally{clearTimeout(timer);}if(response.status===403&&/token/.test(value.error||'')){connectionProblem(true);throw Error('请重新打开工作流配置页。');}if(!response.ok||(value.error&&!['state','scope'].includes(path)))throw Error(value.error||'请求失败');return value;}
async function run(fn,errorId){if(busy)return;busy=true;document.body.setAttribute('aria-busy','true');try{if(errorId)localError(errorId,'');await fn();}catch(e){localError(errorId,e.message);}finally{busy=false;document.body.removeAttribute('aria-busy');availability();}}
document.addEventListener('click',e=>{if(busy){e.preventDefault();e.stopImmediatePropagation();}},true);
function availability(){const ready=!!effective?.bundle;$('saveBtn').disabled=!ready;$('restoreBtn').disabled=!model.base_bundle;$('applyJson').disabled=!model.base_bundle;$('updates').disabled=!model.binding;$('bind').disabled=!$('team').value||!$('workflow').value||!!$('workflow').selectedOptions[0]?.disabled;$('discardBtn').disabled=!(dirty||editorDirty||jsonDirty);$('saveState').textContent=dirty||editorDirty||jsonDirty?'草稿 · 尚未生效':model.needs_sync?'尚未同步':ready?'已保存 · 新需求将使用此流程':'';renderGuidance();}
function renderGuidance(){const ready=!!effective?.bundle,flow=currentView==='flow'&&editingWorkflow,changed=dirty||editorDirty||jsonDirty,saved=ready&&!changed;
 $('welcome').hidden=true;$('workflowHome').hidden=currentView!=='flow'||editingWorkflow;$('backWorkflows').hidden=!flow;$('flowView').hidden=!flow||!ready;$('editorHeading').hidden=!flow||!ready;$('currentBase').hidden=!flow||!model.binding;$('saveBtn').hidden=!flow;$('restoreBtn').hidden=!flow;$('discardBtn').hidden=!flow;
 $('setupProgress').hidden=true;$('librarySetup').hidden=libraryTargets().length>0;
 $('startBasic').disabled=!(model.official_templates||[]).some(t=>t.id==='basic');$('startTeam').disabled=!model.scope;
 for(const [id,active] of [['chooseProgress',!ready],['editProgress',ready&&!saved],['saveProgress',saved]]){if(active)$(id).setAttribute('aria-current','step');else $(id).removeAttribute('aria-current');}
}
function mark(){dirty=true;availability();}
async function guardEditor(){if(jsonDirty)throw Error('请先校验并应用高级配置，或撤销高级配置编辑。');if(editorDirty)await applyEditor();}
async function cleanForRemote(){await guardEditor();if(dirty)throw Error('请先保存当前草稿，或点击「撤销未保存修改」，再切换流程或检查更新。');}
function positionOf(step){return step?.before?'before:'+step.before:step?.after?'after:'+step.after:null;}
function acceptsWriter(step,overlay=draft){return !!step?.independent&&positionOf(step)!=='after:archive'&&(!step.id||overlay.stages.some(s=>s.id===step.id)||pendingAddition?.stage?.id===step.id||step.allow_code_writes);}
function writeHint(step,writes=false){if(positionOf(step)==='after:archive')return '归档后只能读取，不能修改项目代码或归档材料。';if(writes)return ['after:apply.finalize','before:archive'].includes(positionOf(step))?'按 Skill 内容执行；实际修改代码后，系统会要求重新测试和评审。':'按 Skill 内容执行；代码改动由后续测试和评审验证。';return '此位置只读；需要修改代码的 Skill 请安排在允许修改的位置。';}
function automaticSkillPermissions(p,b,orderedSteps=editingSteps()){
 if(b.scope!=='personal'||p.source.kind!=='local')return clone(p.permissions);
 const step=orderedSteps.find(s=>s.id===b.slot);
 return {read_project:true,write_project:acceptsWriter(step),network:true};
}
function registrationFits(item,step){return !!step?.independent&&(Array.isArray(item.source.allowed_positions)&&item.source.allowed_positions.includes(positionOf(step)));}
function pickerStep(){if(pickMode!=='stage')return steps().find(s=>s.id===$('addPosition').value);const [side,anchor]=pickStagePosition.split(':');return {independent:true,[side]:anchor};}
function builtinPositionFits(p,step,view=model){const allowed=p.source.kind==='builtin'?view.builtin_positions?.[p.source.ref]:null;return !allowed||allowed.includes(positionOf(step));}
function pluginPositions(p){return p.source.kind==='builtin'?model.builtin_positions?.[p.source.ref]||Object.keys(stagePositions):Object.keys(stagePositions);}
function positionLabels(p){return pluginPositions(p).map(value=>stagePositions[value]).join('、');}
function pluginFits(p,step,view=model,overlay=draft){const source=p.source.kind==='local'?view.registrations?.[p.source.ref]:null;return !!step?.independent&&builtinPositionFits(p,step,view)&&(p.source.kind!=='local'||(Array.isArray(source?.allowed_positions)&&source.allowed_positions.includes(positionOf(step))))&&(p.source.kind==='local'||!p.permissions.write_project||acceptsWriter(step,overlay));}
function registrationList(){return Object.entries(model.registrations||{}).map(([id,source])=>{const p=draft.plugins.find(p=>p.source.kind==='local'&&p.source.ref===id)||model.base_bundle?.plugins.find(p=>p.source.kind==='local'&&p.source.ref===id);return {id,source,plugin:p,name:source.name||source.root?.split('/').filter(Boolean).at(-1)||id,description:source.description||'此 Skill 暂未提供用途说明。'};});}
async function commit(next,selection=selected,validated=null){for(const stage of next.stages)delete stage.allow_code_writes;const preview=validated||await api('preview',{overlay:next});draft=next;jsonDirty=false;effective=preview;selected=selection;editorDirty=false;mark();render();}
function load(value){model=value;editingWorkflow=!!value.draft_id;draft=clone(value.overlay||empty());effective=value.bundle?value:null;editorDirty=false;dirty=!!value.draft_id;jsonDirty=false;selected=effective?.bundle.bindings.find(b=>b.scope==='personal')?.id||effective?.bundle.bindings[0]?.id||null;renderScope();
 const official=['official','catalog'].includes(value.binding?.kind);renderPlatformStatus();
 $('updates').textContent=value.binding?.kind==='catalog'?'查看平台新版':value.needs_sync?'同步所选流程':'检查更新';
 $('restoreBtn').textContent=official?'清空个人补充':'恢复团队配置';$('confirmTitle').textContent=official?'清空个人补充':'恢复团队配置';
 if(value.binding){if(value.binding.endpoint){$('endpoint').value=value.binding.endpoint;}
 $('baseName').textContent=value.binding.kind==='catalog'?'平台推荐 / '+value.binding.template_id+' · '+value.binding.version:official?'HelixHarness / '+(value.official_templates.find(t=>t.id===value.binding.template_id)?.name||value.binding.template_id):(value.binding.team_id||'当前团队')+' / '+(value.binding.workflow_id||value.binding.project_id);
 $('baseInfo').textContent=value.bundle?(official?'基于官方模板 · 附加插件可自由修改，个人配置仅本机生效。':'团队流程 v'+value.bundle.revision+' · 团队必需步骤保留，个人配置仅本机生效。'):value.needs_sync?'已选择流程，但当前工作目录尚未同步。请同步已启用的流程，或从推荐工作流重新选择。':'已绑定，但配置暂不可用。请检查平台版本或个人覆盖。';
 }else{$('baseName').textContent='尚未选择工作流';$('baseInfo').textContent='从官方模板或团队流程开始，再加入个人 Skill。';}render();}
function renderScope(){renderExecutionFilters();const global=model.scope==='global';$('workflowScope').textContent=global?'适用范围：全局默认（单独配置的目录除外）':'适用目录：'+model.repo_root;$('inheritBtn').hidden=global;$('inheritBtn').disabled=!model.global_available;}
$('inheritBtn').onclick=()=>run(async()=>{await guardEditor();localError('inheritError','');$('inheritDialog').showModal();});
$('inheritConfirm').onclick=()=>run(async()=>{load(await api('inherit',{}));$('inheritDialog').close();message('已预览全局流程。保存后移除项目差异并恢复继承。');},'inheritError');
async function showView(name){await guardEditor();if(name!==currentView)clearMessage();currentView=name;const library=name==='library';$('libraryView').hidden=!library;$('executionsView').hidden=name!=='executions';$('preferencesView').hidden=name!=='preferences';for(const [id,view] of [['flowNav','flow'],['libraryNav','library'],['executionsNav','executions'],['preferencesNav','preferences']]){const active=name===view;$(id).classList.toggle('active',active);if(active)$(id).setAttribute('aria-current','page');else $(id).removeAttribute('aria-current');}$('pageTitle').textContent=library?'插件库':model.editing_profile?.name||model.workflow_library?.profiles.find(p=>p.id===model.workflow_library.active_id)?.name||'编辑工作流';$('pageSubtitle').textContent=library?'我的插件与官方插件分区管理。':'调整节点与插件，保存后用于新需求。';renderLibrary();renderWorkflowHome();renderGuidance();if(name==='executions')await refreshExecutions();}
async function expandRecommendations(){await cleanForRemote();editingWorkflow=false;await showView('flow');$('officialWorkflows').scrollIntoView({block:'start',behavior:'smooth'});}

function render(){availability();$('overlay').value=JSON.stringify(draft,null,2);renderFlow();renderLibrary();renderWorkflowHome();}
function renderFlow(){
 if(!effective?.bundle){$('flow').innerHTML=`<div class="wp-empty"><h3>还没有可用的流程</h3><p>${model.needs_sync?'当前工作目录还没有可用的流程副本。点击「同步所选流程」；若团队流程尚未发布启用，可从推荐工作流选择其他流程。':'先从推荐工作流选择模板或团队流程，再开始个人配置。'}</p></div>`;return;}
 const bindings=effective.bundle.bindings,groups=[];
 for(const step of steps()){const key=step.independent?step.id:step.stage;if(groups.at(-1)?.id!==key)groups.push({id:key,custom:step.independent,step,steps:[]});groups.at(-1).steps.push(step);}
 const card=b=>{const p=plugin(b.plugin_id),personal=b.scope==='personal';return `<div class="wp-plugin-card"><button class="wp-plugin-node ${personal?'personal':''} ${selected===b.id?'selected':''}" data-select="${esc(b.id)}" aria-pressed="${selected===b.id}"><span class="wp-plugin-icon">＋</span><span class="wp-plugin-info"><span class="wp-node-kind">附加插件 · ${personal?'个人补充':'继承自团队'}</span><strong>${esc(p.name)}</strong><small>${triggerLabel(b)} · 点击查看配置</small></span><span class="wp-node-status ">配置 →</span></button>${personal?`<button type="button" class="wp-remove-plugin danger" data-remove-plugin="${esc(b.id)}" aria-label="移除插件：${esc(p.name)}">移除</button>`:''}</div>`;};
 const renderStep=step=>{if(step.kind==='core')return `<div class="wp-core"><strong>${esc(names[step.id]||stepName(step))}</strong><span>HelixHarness 固有步骤</span></div>`;const entries=bindings.filter(b=>b.slot===step.id);if(!step.independent)return entries.length?`<section class="wp-slot"><h3>已有配置 · ${esc(stepName(step))}</h3>${entries.map(card).join('')}</section>`:'';return `<section class="wp-slot"><div class="wp-slot-head"><h3>${esc(step.independent?'阶段内的插件':stepName(step))}</h3><span>${!entries.length?'尚未添加插件':step.allow_code_writes?'含修改代码的插件':'插件声明：只读'}</span></div>${entries.map(card).join('')}<button class="wp-add-plugin" data-add="${esc(step.id)}">＋ 添加插件${entries.length?'':'<small>按需添加，也可以留空</small>'}</button></section>`;};
 $('flow').innerHTML=groups.map((group,index)=>{const personal=effective.provenance.stage_sources?.[group.id]==='personal',items=group.steps;
 let content=items.map(renderStep).join('');if(group.id==='apply'){const sections=[{name:'实现',steps:[]},{name:'测试',steps:[]},{name:'评审',steps:[]}];let i=0;for(const step of items){sections[i].steps.push(step);if(step.id==='apply.implementation')i=1;if(step.id==='apply.final_tests')i=2;}content=sections.map(part=>`<section class="wp-apply-section"><h4>${part.name}</h4>${part.steps.map(renderStep).join('')}</section>`).join('');}
 const title=group.custom?stepName(group.step):{propose:'需求确认',apply:'实现与验证',archive:'归档'}[group.id]||group.id;
 const count=bindings.filter(b=>items.some(step=>step.id===b.slot)).length;
 const anchor=group.custom?(group.step.before?null:group.step.after):{propose:'propose',apply:'apply.finalize',archive:'archive'}[group.id];
 const next=groups[index+1],sameAnchor=next?.custom&&!next.step.before&&next.step.after===anchor;
 const gap=position=>`<div class="wp-stage-gap"><button data-stage="${esc(position)}">＋ 在${esc(stagePositions[position])}添加阶段</button></div>`;
 const before=group.custom?'':gap('before:'+{propose:'propose',apply:'apply.implementation',archive:'archive'}[group.id]);
 return `${before}<details data-stage-panel="${esc(group.id)}" ${closedStages.has(group.id)?'':'open'} class="wp-stage ${group.custom?'wp-custom-stage':''}"><summary class="wp-stage-heading"><span class="wp-stage-number">${group.custom?'＋':{propose:'01',apply:'02',archive:'03'}[group.id]||''}</span><div><h3>${esc(title)} <span class="wp-kind-label ${group.custom?'wp-type-stage':'wp-type-core'}">${group.custom?'自定义阶段':'固有阶段'}</span></h3><p>${group.custom?(personal?'个人自定义阶段':'继承自团队'):{propose:'明确需求范围与验收标准',apply:'TDD 实现 → 测试 → 独立评审',archive:'检查证据，完成需求'}[group.id]}</p></div><span class="wp-stage-summary">${count?count+' 个插件':group.custom?'可添加插件':'内置核心'} <i>⌄</i></span></summary>${personal?`<div class="wp-stage-settings"><button class="quiet small danger" data-remove-stage="${esc(group.id)}">移除阶段</button></div>`:''}<div class="wp-stage-track">${content}</div>${group.custom?`<p class="wp-mutation-note">${esc(writeHint(group.step,group.step.allow_code_writes))}</p>`:''}</details>${anchor&&!sameAnchor?gap('after:'+anchor):''}`;
 }).join('');
 const disabled=effective.provenance.disabled_bindings||[];if(disabled.length)$('flow').innerHTML+='<section class="wp-stage disabled-group"><div class="wp-stage-heading"><h3>已在本机停用</h3></div><div class="wp-stage-track">'+disabled.map(id=>`<button class="wp-plugin-node disabled" data-select="${esc(id)}"><span class="wp-plugin-info"><strong>${esc(plugin(binding(id).plugin_id).name)}</strong><small>团队可选 · 点击恢复</small></span></button>`).join('')+'</div></section>';
}
$('flow').addEventListener('toggle',e=>{const id=e.target.dataset.stagePanel;if(id&&e.target.isConnected){if(e.target.open)closedStages.delete(id);else closedStages.add(id);}},true);
function renderLibrary(){
 const q=$('librarySearch').value.trim().toLowerCase(),source=$('librarySource').value,entries=registrationList();
 const remoteIds=new Set(platformEntries('plugins').map(e=>e.id));
 const builtins=builtinCatalog().filter(p=>p.source.kind==='builtin'&&!p.id.startsWith('catalog.')&&!remoteIds.has(p.id)&&(p.name+p.id+p.description).toLowerCase().includes(q));
 const localCards=entries.filter(s=>(s.name+s.id+s.description).toLowerCase().includes(q)).map(s=>`<article class="skillcard skillcard-personal"><div class="skillcard-top"><span class="library-icon" aria-hidden="true">SK</span><span class="pill">本机 Skill</span></div><h3>${esc(s.name)}</h3><p class="skill-description">${esc(s.description)}</p><p class="skill-positions muted tiny">适用位置：${esc((s.source.allowed_positions||[]).map(value=>stagePositions[value]||value).join('、'))}</p><details><summary>目录与入口</summary><p class="mono">${esc(s.source.root)} / ${esc(s.source.entry)}</p></details><div class="cardfoot"><button class="small" data-use="${esc(s.id)}" ${libraryTargets().length?'':'disabled'}>添加到工作流 →</button></div></article>`).join('')||(q?'<div class="empty">没有匹配的本机 Skill，请调整搜索条件。</div>':'<div class="empty library-empty"><span class="library-empty-icon" aria-hidden="true">＋</span><div><strong>把常用 Skill 收进这里</strong><p>点击右上角「接入自己的 Skill」关联本机目录，之后可在不同工作流中复用。</p></div></div>');
 const cards=builtins.map(p=>officialPluginCard(p,{badge:'官方 · 已内置',buttons:`<button class="small" data-builtin="${esc(p.id)}" ${libraryTargets().length?'':'disabled'}>添加到工作流 →</button>`})).join('')||'<div class="empty">没有匹配的内置插件，请调整搜索条件。</div>';
 $('library').innerHTML=(source!=='official'?'<div class="plugin-library-group"><div class="library-group-heading"><h2>我的插件</h2><span>本机接入 · 自由复用</span></div><div class="library">'+localCards+'</div></div>':'')+(source!=='personal'?'<div class="plugin-library-group"><div class="library-group-heading"><h2>官方插件</h2><span>HelixHarness 提供</span></div><div class="library">'+(builtins.length?cards:'')+platformCards('plugins',q)+'</div></div>':'');
}

const typeNames={string:'文本',boolean:'是 / 否',integer:'整数',number:'数值',object:'一组命名信息（JSON 对象）',array:'一组条目（JSON 列表）'};
const typeExamples={string:'一段说明文字',boolean:'true 表示是，false 表示否',integer:'3',number:'0.8',object:'{"name":"示例"}',array:'["条目一","条目二"]'};
function fieldHelp(text,example,id=''){return `<small class="field-help" ${id?`id="${id}"`:''}>${esc(text)}<span class="field-example">例如：${esc(example)}</span></small>`;}
const parameterHelp={osim:['测试环境','可暂不填，QA 执行时提示补齐已有测试环境编号；不会创建或部署环境。','osim123'],loan_auto_root:['本机测试工具目录','可暂不填，QA 执行时提示补齐已安装的 loan-auto 工具目录。','/Users/me/tools/loan-auto'],threads:['同时执行的任务数','控制同时跑多少个测试任务；不确定时保留默认值。','3 表示同时最多执行 3 个任务']};
function field(key,schema,value,attrs=''){
 const type=schema.type,known=parameterHelp[key],label=esc(schema.title||known?.[0]||key)+(schema._required?'（必填）':''),required=schema._required?'required':'',example=schema.enum?schema.enum[0]:schema.default;
 const help=fieldHelp(schema.description||known?.[1]||`传给插件的「${key}」设置，按插件说明填写${schema._required?'，此项必填':'；不需要时可以留空'}。`,example!==undefined?(typeof example==='string'?example:JSON.stringify(example)):known?.[2]||typeExamples[type]||'按插件说明填写');
 if(schema.enum)return `<label>${label}<select ${attrs} ${required}><option value="">请选择</option>${schema.enum.map(v=>`<option value="${esc(JSON.stringify(v))}" ${JSON.stringify(value)===JSON.stringify(v)?'selected':''}>${esc(v)}</option>`).join('')}</select>${help}</label>`;
 if(type==='boolean')return `<label class="check wp-check-row"><input type="checkbox" ${attrs} ${value?'checked':''}><span>${label}${help}</span></label>`;
 if(['object','array'].includes(type))return `<label>${label}<textarea ${attrs} ${required} placeholder='${esc(typeExamples[type])}'>${esc(value===undefined?'':JSON.stringify(value))}</textarea>${help}</label>`;
 return `<label>${label}<input ${attrs} ${required} type="${['integer','number'].includes(type)?'number':'text'}" ${type==='integer'?'step="1"':''} ${schema.minimum!==undefined?'min="'+schema.minimum+'"':''} value="${esc(value??'')}">${help}</label>`;
}
function priorBindings(b,orderedSteps=editingSteps()){const all=effective.bundle.bindings,index=all.findIndex(x=>x.id===b.id),position=orderedSteps.findIndex(s=>s.id===b.slot);return all.filter((prior,i)=>{const n=orderedSteps.findIndex(s=>s.id===prior.slot);return prior.id!==b.id&&(n<position||(n===position&&(index<0||i<index)));});}
function availableContexts(b){const ordered=editingSteps(),position=ordered.findIndex(s=>s.id===b.slot),producers={spec:'propose',tasks:'propose',verify_report:'apply.finalize'};return Object.entries(contexts).filter(([key])=>key!=='feature'&&(!producers[key]||ordered.findIndex(s=>s.id===producers[key])>=0&&ordered.findIndex(s=>s.id===producers[key])<position));}
function dependencyOptions(b){
 const choices=availableContexts(b).filter(([key])=>!['environment','manual_results'].includes(key)).map(([key,[label,type]])=>({value:'context:'+key,label:'HelixHarness · '+label,key,schema:{type},source:{context:key}}));
 for(const prior of priorBindings(b)){const p=plugin(prior.plugin_id);for(const key of p.outputs.required||[])choices.push({value:'artifact:'+prior.id+'.'+key,label:'前置插件 · '+p.name+' → '+(p.outputs.properties[key].title||key)+'（'+prior.id+'）',key,schema:clone(p.outputs.properties[key]),source:{artifact:prior.id+'.'+key}});}
 choices.push({value:'file_path',label:'自定义 · 本地文件',key:'file_path',schema:{type:'string',description:'本地文件路径，由 Agent 按 Skill 需要读取。'}},{value:'directory',label:'自定义 · 本地目录',key:'directory_path',schema:{type:'string',description:'本地目录路径，由 Agent 按 Skill 需要读取。'}},{value:'json_text',label:'自定义 · 内容（JSON）',key:'custom_input',schema:{type:'string',title:'自定义内容（JSON）',description:'用户提供的 JSON 文本。'}});return choices;
}
function jsonTextInput(schema){return schema?.type==='string'&&schema.title==='自定义内容（JSON）';}
function inputSourceValue(source,schema){if(source&&Object.hasOwn(source,'literal')&&jsonTextInput(schema))return 'json_text';const kind=Object.keys(source||{})[0]||'';return ['context','artifact'].includes(kind)?kind+':'+source[kind]:kind;}
function uniqueInputName(base){base=base.replace(/[^A-Za-z0-9_]/g,'_');if(!/^[A-Za-z]/.test(base))base='input_'+base;base=base.slice(0,56);let key=base,n=2;while(Object.hasOwn(editor.plugin.inputs.properties,key))key=base+'_'+n++;return key;}
function inputDialogChoices(){
 if(inputEditingKey===null)return dependencyOptions(editor.binding);
 const key=inputEditingKey,schema=editor.plugin.inputs.properties[key];
 const choices=inputChoices(editor.binding,schema,key).map(([value,label])=>({value,label,key,schema}));
 if(jsonTextInput(schema)){const at=choices.findIndex(item=>item.value==='literal');if(at>=0)choices.splice(at,1);choices.push({value:'json_text',label:'自定义 · 内容（JSON）',key,schema});}
 const original=inputSourceValue(editor.binding.inputs[key],schema);
 if(original&&!choices.some(item=>item.value===original))choices.push({value:original,label:'原有来源（请确认仍有效）',key,schema});
 return choices;
}
function selectedDependency(){return inputDialogChoices().find(item=>item.value===$('dependencySource').value);}
function selectDependency(){
 const item=selectedDependency();if(!item)return;
 const path=['file','file_path','directory'].includes(item.value),json=['literal','json_text'].includes(item.value);
 $('dependencyPathLabel').hidden=!path;$('dependencyPath').required=path;
 $('dependencyJsonLabel').hidden=!json;$('dependencyJson').required=json;
 $('dependencyPathHelp').textContent=item.value==='file'?'原有文件内容绑定，运行时读取文件内容。':'文件和目录传入实际路径；执行 Agent 读取文件内容，目录按任务需要选择文件读取。';
 $('selectDependencyPath').textContent=item.value==='directory'?'选择目录':'选择文件';$('selectDependencyPath').disabled=false;
 $('dependencyPath').placeholder=item.value==='directory'?'例如 /Users/me/project/src/services':'例如 /Users/me/project/docs/requirements.md';
 $('dependencyJsonHelp').textContent=item.value==='json_text'?'填写有效 JSON，作为文本传给 Agent。例如 {"说明":"重点检查边界情况"}，或 "补充说明"。':'填写有效 JSON，内容需符合这个输入原有的格式。';
}
function openInputDependency(key=null){
 editor=captureEditor();inputEditingKey=key;
 const choices=inputDialogChoices();$('dependencySource').innerHTML=choices.map(item=>`<option value="${esc(item.value)}">${esc(item.label)}</option>`).join('');
 $('dependencySource').required=key===null;$('dependencySource').value=key===null?choices[0]?.value||'':inputSourceValue(editor.binding.inputs[key],editor.plugin.inputs.properties[key]);
 $('inputDependencyTitle').textContent=key===null?'添加插件输入':'更换输入产物';
 $('dependencySubmit').textContent=key===null?'添加输入':'确认更换';$('dependencyContinue').hidden=key!==null;
 $('dependencyRequired').disabled=key!==null;
 $('dependencyRequired').checked=key===null||!!editor.plugin.inputs.required?.includes(key);
 const source=editor.binding.inputs[key]||{},kind=Object.keys(source)[0];
 $('dependencyPath').value=['file','file_path','directory'].includes(kind)?source[kind]:'';
 $('dependencyJson').value=kind==='literal'?(jsonTextInput(editor.plugin.inputs.properties[key])?source.literal:JSON.stringify(source.literal,null,2)):'';
 localError('dependencyError','');$('dependencyStatus').textContent='';selectDependency();$('inputDependencyDialog').showModal();
}
$('dependencySource').onchange=selectDependency;
$('selectDependencyPath').onclick=()=>run(async()=>{
 const source=$('dependencySource').value,button=$('selectDependencyPath'),label=button.textContent;
 button.disabled=true;$('dependencySource').disabled=true;button.textContent='正在选择…';
 try{const result=await api('select-input-path',{kind:source==='directory'?'directory':'file'},135000);
  if(result.path&&$('inputDependencyDialog').open&&$('dependencySource').value===source)$('dependencyPath').value=result.path;
 }finally{button.disabled=false;$('dependencySource').disabled=false;button.textContent=label;}
},'dependencyError');

$('inputDependencyForm').onsubmit=e=>{e.preventDefault();run(()=>{
 const item=selectedDependency();if(!item)throw Error('请先选择可用的输入产物。');const key=inputEditingKey??uniqueInputName(item.key);
 if(key==='manual_results'&&item.value&&item.value!=='context:manual_results')throw Error('manual_results 专用于本地人工验收证据，请使用其他输入名称。');
 let source=item.source;
 if(!source&&item.value){const at=item.value.indexOf(':');if(at>=0)source={[item.value.slice(0,at)]:item.value.slice(at+1)};
 else if(['literal','json_text'].includes(item.value)){const raw=$('dependencyJson').value;const value=readEditorJson(raw,'自定义内容');source={literal:item.value==='json_text'?raw:value};}
 else{const path=$('dependencyPath').value.trim();if(!path)throw Error('请填写文件或目录的绝对路径。');source={[item.value]:path};}}
 if(inputEditingKey===null){editor.plugin.inputs.properties[key]=clone(item.schema);if($('dependencyRequired').checked)editor.plugin.inputs.required=[...new Set([...(editor.plugin.inputs.required||[]),key])];}
 if(source)editor.binding.inputs[key]=clone(source);else delete editor.binding.inputs[key];
 editorDirty=true;drawEditor();availability();
 if(e.submitter?.id==='dependencyContinue'&&inputEditingKey===null){$('dependencyStatus').textContent='已添加 '+item.label+'，可以继续添加。';$('dependencyPath').value='';$('dependencyJson').value='';localError('dependencyError','');selectDependency();}
 else $('inputDependencyDialog').close();
 },'dependencyError');};
function inputReferenceLabel(source,p,key,schema,workflow){
 if(!source)return '尚未选择产物';
 if(source.context)return contexts[source.context]?.[0]||source.context;
 if(source.artifact){const dot=source.artifact.lastIndexOf('.'),id=source.artifact.slice(0,dot),name=source.artifact.slice(dot+1),prior=workflow?.bindings?.find(b=>b.id===id),producer=skillPresentation(workflow?.plugins?.find(p=>p.id===prior?.plugin_id),workflow?.registrations||model.registrations);return '前置插件 · '+(producer?.name||id)+' → '+(producer?outputName(producer,name):name);}
 return source.directory?'本地目录路径':source.file_path?'本地文件路径':source.file?'本地文件内容（原有绑定）':Object.hasOwn(source,'literal')?jsonTextInput(schema)?'自定义内容（JSON）':'直接填写固定内容（JSON）':'尚未选择产物';
}
function inputDependencyRow(b,p,key,schema,{readonly=false,workflow=effective?.bundle}={}){
 const source=b.inputs?.[key],value=inputSourceValue(source,schema),kind=Object.keys(source||{})[0];
 const label=inputReferenceLabel(source,p,key,schema,workflow);
 const raw=kind==='literal'?(jsonTextInput(schema)?source.literal:JSON.stringify(source.literal)):source?.[kind];
 return `<div class="editor-row" data-input-row="${esc(key)}"><div class="row-head"><strong>${esc(label)}${p.inputs.required?.includes(key)?'（必填）':''}</strong>${readonly?'':`<div><button type="button" class="quiet small" data-change-input="${esc(key)}">${value?'更换':'选择产物'}</button><button type="button" class="quiet small danger" data-delete-input="${esc(key)}">移除</button></div>`}</div>${['file','file_path','directory','literal'].includes(kind)?`<p class="mono">${esc(raw)}</p>`:''}<p class="muted tiny">输入名称：${esc(key)} · ${esc(typeNames[schema.type]||schema.type)}</p></div>`;
}

function inputChoices(b,schema,key){if(key==='automation'&&builtinRef(editor?.plugin||plugin(b.plugin_id))==='qa-test')return [['','请选择前面的 QA 用例补强结果'],...qaFinalSources(b).map(v=>['artifact:'+v.id+'.automation','QA 用例补强：'+plugin(v.plugin_id).name+'（'+v.id+'）'])];if(key==='manual_results')return [['','未提供'],['context:manual_results','本地人工验收证据']];const choices=[['','不传入'],...availableContexts(b).filter(([,v])=>v[1]===schema.type).map(([k,v])=>['context:'+k,v[0]])];for(const prior of priorBindings(b)){const p=plugin(prior.plugin_id);for(const name of p.outputs.required||[])if(p.outputs.properties[name]?.type===schema.type||(p.outputs.properties[name]?.type==='integer'&&schema.type==='number'))choices.push(['artifact:'+prior.id+'.'+name,'前面插件的结果：'+stepName(editingSteps().find(s=>s.id===prior.slot))+' / '+p.name+' → '+name+'（'+prior.id+'）']);}if(schema.type==='string')choices.push(['file_path','本地文件路径'],['directory','本地目录路径']);choices.push(['literal','直接填写固定内容（JSON）']);return choices;}

const coreStages={propose:['需求确认（Propose）','propose'],apply:['实现与验证（Apply）','apply.implementation'],archive:['归档（Archive）','archive']};
function contextTargets(b,ordered=editingSteps()){const position=ordered.findIndex(s=>s.id===b.slot);return Object.entries(coreStages).filter(([,v])=>position>=0&&position<ordered.findIndex(s=>s.id===v[1]));}
function outputName(p,key){return p.outputs.properties[key]?.title||(builtinRef(p)?{cases:'测试用例',automation:'自动化用例',review:'检查结论'}[key]:null)||key;}
function coreContextFields(b,p,{readonly=false,ordered=editingSteps()}={}){
 const targets=contextTargets(b,ordered),required=p.outputs.required||[];
 const rows=Object.entries(p.outputs.properties||{}).filter(([name])=>!receiptPlugin(p)||name==='artifacts').map(([name,schema])=>{
  const selected=b.core_context?.[name]||[],available=new Set(targets.map(([id])=>id));
  const options=Object.entries(coreStages).filter(([id])=>available.has(id)||selected.includes(id));
  return `<div class="editor-row"><strong>${esc(outputName(p,name))}</strong>${required.includes(name)?options.map(([stage,[label]])=>`<label class="check wp-check-row"><input type="checkbox" data-core-output="${esc(name)}" data-core-stage="${stage}" ${readonly?'disabled':''} ${selected.includes(stage)?'checked':''}><span>交给${esc(label)}参考${available.has(stage)?'':'（执行位置不匹配，请取消）'}${fieldHelp(receiptPlugin(p)?'勾选后，核心流程会读取文件内容；目录先查看结构，再按当前任务读取相关文件。':'勾选后，核心流程会收到原约定中的结果内容。',`供${label}执行时参考。`)}</span></label>`).join('')||'<p class="muted tiny">插件在这些步骤之后才执行，无法再把结果交给它们。</p>':'<p class="muted tiny">此结果不保证每次都有。先把它设为必须提供，才能交给后续步骤参考。</p>'}</div>`;
 }).join('');
 return `<div class="section"><h3>供后续核心流程参考的产物（可选）</h3>${fieldHelp('仅为后续核心流程提供参考材料；是否暂停仍由“失败是否暂停”控制。','把需求分析报告交给「实现与验证」，让 AI 写代码时参考。')}${rows||'<p class="muted tiny">由 Agent 根据 Skill 的实际产物填写清单。</p>'}<p class="muted tiny">其他插件需要这些产物时，在下游插件的「插件输入」中选择产物清单即可。</p></div>`;
}
function inheritedDetails(b,p){const inputs=Object.entries(b.inputs||{}).map(([key,v])=>{const type=Object.keys(v)[0],value=type==='context'?contexts[v.context]?.[0]||v.context:type==='literal'?JSON.stringify(v.literal):type==='artifact'?'前置产物：'+v.artifact:type==='directory'?'本地目录：'+v.directory:'本地文件：'+(v.file_path||v.file);return `<div class="mapping"><span>${esc(key)}</span><span>${esc(value)}</span></div>`;}).join('');const rule=builtinRef(p)?'由插件按约定报告通过或失败':'通过、不通过或无法判断'+(requiresArtifacts(p)?' · 必须生成产物':'');return `<div class="section"><h3>团队预设的材料与结果</h3><p class="muted tiny">读取材料</p>${inputs||'<p class="muted tiny">未声明输入</p>'}<p class="muted tiny">产出：${esc(Object.keys(p.outputs.properties||{}).join('、')||'未声明')}</p><p class="muted tiny">完成条件：${esc(rule)}</p><p class="muted tiny">${p.permissions.write_project?'需要修改项目代码':'只读取项目'} · ${p.permissions.network?'运行时需要联网':'不使用网络'}</p></div>`;}
function renderInspector(){const b=binding(selected);if(!b)return;editor={binding:clone(b),plugin:clone(plugin(b.plugin_id))};editorDirty=false;$('additionTitle').textContent='配置插件';drawEditor();$('additionDialog').showModal();}
async function removePlugin(id){
 if(jsonDirty)throw Error('请先应用或撤销高级配置。');
 const b=binding(id),next=clone(draft);
 if(b.scope==='personal'){
  preventDependencyRemoval(id);
  next.bindings=next.bindings.filter(v=>v.id!==id);
  next.plugins=next.plugins.filter(v=>next.bindings.some(x=>x.plugin_id===v.id));
 }else{delete next.overrides[id];if(next.base_bindings)delete next.base_bindings[id];}
 await commit(next,b.scope==='personal'?null:id);
 if($('additionDialog').open)$('additionDialog').close();
 message(b.scope==='personal'?'已从草稿移除插件，点击「保存并使用」后生效。':'已恢复团队设置，点击「保存并使用」后生效。');
}
const receiptPlugin=p=>p.adapter?.kind==='agent-receipt';
const requiresArtifacts=p=>p.adapter?.require_artifacts===true;
function configureResult(p,requireArtifacts){
 if(builtinRef(p))return;
 if(typeof requireArtifacts!=='boolean')throw Error('请选择是否必须生成产物。');
 if(!model.result_output_schema)throw Error('请刷新页面以加载插件输出约定。');
 p.outputs=clone(model.result_output_schema);p.adapter={kind:'agent-receipt',version:2,require_artifacts:requireArtifacts};
}
function outputExplanation(p){return builtinRef(p)?'内置插件按固定约定交付检查结论和产物。':'执行后统一报告：通过、不通过或无法判断。';}
function resultFields(p,{readonly=false}={}){
 if(builtinRef(p))return '<div class="section"><h3>插件输出</h3><p class="muted">'+esc(outputExplanation(p))+'</p></div>';
 return `<div class="section"><h3>插件输出</h3><p class="muted">${esc(outputExplanation(p))}</p><label class="check wp-check-row"><input ${readonly?'disabled data-require-artifacts':'id="requireArtifacts"'} type="checkbox" ${requiresArtifacts(p)?'checked':''}><span>必须生成产物</span></label><p class="field-help">勾选后，只有结论通过且至少交付一个实际文件或目录，才算成功。未勾选也可以生成产物。</p><p class="muted tiny">产物按 Skill 原有目录生成，由执行 Agent 登记实际路径，无需填写文件名或协议字段。</p></div>`;
}
function pluginConfigurationFields(b,p,{readonly=false,workflow=effective?.bundle,ordered=editingSteps()}={}){
 const inputRows=Object.entries(p.inputs.properties||{}).map(([key,schema])=>inputDependencyRow(b,p,key,schema,{readonly,workflow})).join('');
 return `<div class="plugin-configuration ${readonly?'is-readonly':''}"><div class="section"><h3>插件输入</h3>${fieldHelp('选择执行到此处已生成的 HelixHarness 产物或前置插件输出，运行时自动传给当前插件。','把「需求规格」交给需求检查插件，或使用前面插件生成的报告。')}${inputRows||'<p class="muted tiny">尚未配置输入依赖；只有 Skill 需要这些产物时才添加。</p>'}${readonly?'':'<button type="button" id="newInput" class="quiet small">＋ 选择输入产物</button>'}</div>${resultFields(p,{readonly})}${coreContextFields(b,p,{readonly,ordered})}</div>`;
}
function triggerLabel(b){return b.trigger==='manual'?'手动触发 · 不阻断流程':b.required?'自动触发 · 失败时暂停':'自动触发 · 失败后继续';}
function toolDependencyHint(p){return p.source.kind!=='builtin'?'<p class="note skill-tool-check">工具依赖由 AI 按 Skill 在执行时检查，无需额外配置。缺少工具、环境或权限时会说明原因，不会当作成功。</p>':'';}
function drawEditor(){const b=editor.binding,p=editor.plugin,personal=b.scope==='personal';
 const advancedOpen=($('editorAdvanced')?.dataset.binding===b.id&&$('editorAdvanced').open);
 const position=stepName(editingSteps().find(s=>s.id===b.slot)||{id:b.slot});
 $('additionEditor').innerHTML=`
 <div class="wp-inspector-title"><h2>插件配置</h2><p class="wp-muted">查看 Skill 信息，选择触发方式并配置输入材料。</p></div>
 <form id="editorForm">
 <div class="inspecthead"><span class="pill ${personal?'personal':'team'}">${personal?'个人插件':b.required?'团队必需插件':'团队可选插件'}</span>${dependencyNote(p)}</div>
 <div class="inspectbody">
 <div class="editor-basics">
 <dl class="skill-summary" aria-label="Skill 信息"><div><dt>Skill 名称</dt><dd id="skillName">${esc(p.name)}</dd></div><div><dt>用途</dt><dd id="skillPurpose">${esc(p.description||'此 Skill 暂未提供用途说明。')}</dd></div><div><dt>所在节点</dt><dd id="skillNode">${esc(position)}</dd></div></dl>
 ${toolDependencyHint(p)}
 <label>触发方式<select id="editTrigger" ${personal?'':'disabled'}><option value="auto" ${b.trigger!=='manual'?'selected':''}>自动：流程到达此处时执行</option><option value="manual" ${b.trigger==='manual'?'selected':''}>手动：需要时主动调用</option></select></label><p class="field-help">手动插件不会自动执行，也不作为主流程门禁。所在节点是最早可调用的位置；调用时检查阶段完成情况和输入依赖。</p>
 <div id="automaticFailurePolicy" class="pause-setting" ${b.trigger==='manual'?'hidden':''}><label class="check wp-check-row"><input id="editRequired" type="checkbox" aria-describedby="editRequiredHelp" ${b.required?'checked':''} ${personal?'':'disabled'}><span>失败是否暂停</span></label>${fieldHelp(personal?'勾选：插件失败或无法确认通过时，暂停后续流程。未勾选：记录结果后继续。':'是否暂停由团队设置，个人不能修改。勾选表示未通过时会暂停后续流程。','关键质量检查可勾选；仅收集参考资料时通常不勾选。','editRequiredHelp')}</div>
 </div>
 <details id="editorAdvanced" class="editor-advanced" data-binding="${esc(b.id)}" ${advancedOpen?'open':''}>
 <summary><span>高级配置<small>插件输入和输出</small></span></summary>
 <p class="note">通常保留插件自带的设置即可。需要改变材料来源或结果判断时再展开调整。下面的例子只说明填法，请以插件实际支持的内容为准。</p>
 ${personal?pluginConfigurationFields(b,p):`<div class="section"><p class="note">这里只调整自己的使用方式，不会修改团队原配置。</p>${!b.required?`<label class="check wp-check-row"><input id="teamEnabled" type="checkbox" ${draft.overrides[b.id]?.disabled?'':'checked'}><span>在我的流程中使用${fieldHelp('取消勾选后，本机新需求不再运行这个可选插件。','暂时不需要团队提供的资料汇总时，可以取消勾选。')}</span></label>`:'<p class="muted tiny">团队要求执行的插件不能在本机停用。</p>'}</div>${inheritedDetails(b,p)}`}
 ${personal?`<details class="editor-source"><summary>Skill 来源</summary><p class="mono">${esc(p.source.kind==='local'?model.registrations[p.source.ref]?.root||'本机登记缺失':p.source.kind==='builtin'?'HelixHarness 内置':'共享资源包')} / ${esc(p.source.kind==='local'?model.registrations[p.source.ref]?.entry||'SKILL.md':p.source.entry||'')}</p></details>`:''}
 </details>
 <div id="editorError" class="formerror" role="alert" hidden></div></div>
 ${pendingAddition?'<div class="inspectfoot addition-actions"><button type="button" id="cancelAddition">取消</button><button type="submit" class="wp-primary primary" id="confirmAddition">确认添加</button></div>':`<div class="inspectfoot addition-actions"><button type="button" id="cancelEdit">取消</button><button type="submit" class="wp-primary primary" id="confirmEdit">确认修改</button></div><p class="wp-inspector-foot">修改保留在草稿中，点击「保存并使用」后用于新需求。</p>`}</form>`;
 $('editorForm').addEventListener('invalid',e=>{for(let parent=e.target.parentElement;parent;parent=parent.parentElement)if(parent.tagName==='DETAILS')parent.open=true;localError('editorError','请填写标出的必填项；高级配置已自动展开。');},true);
 $('editorForm').addEventListener('input',()=>{editorDirty=true;availability();});$('editorForm').addEventListener('change',e=>{editorDirty=true;availability();});
 $('editTrigger').onchange=()=>{$('automaticFailurePolicy').hidden=$('editTrigger').value==='manual';editorDirty=true;availability();};
 $('editorForm').onsubmit=e=>{e.preventDefault();run(applyEditor,'editorError');};if(pendingAddition){$('cancelAddition').onclick=()=> $('additionDialog').close();}else{$('cancelEdit').onclick=()=> $('additionDialog').close();}
 if(personal)$('newInput').onclick=()=>run(()=>openInputDependency(),'editorError');
}
function readEditorJson(raw,label){try{return JSON.parse(raw);}catch{throw Error('「'+label+'」格式不正确。文字请加双引号，例如 \"通过\"；数字直接填 3，是 / 否填 true 或 false；成组信息用 {...} 或 [...]。');}}
function valueOf(el,schema){if(schema.enum)return el.value===''?undefined:JSON.parse(el.value);if(schema.type==='boolean')return el.checked;if(el.value==='')return undefined;if(['object','array'].includes(schema.type))return readEditorJson(el.value,schema.title||el.dataset.param||'运行选项');if(['number','integer'].includes(schema.type)){const n=Number(el.value);if(!Number.isFinite(n))throw Error('请输入有效数值');return n;}return el.value;}
function captureEditor(){const b=clone(editor.binding),p=clone(editor.plugin),form=$('editorForm');for(const el of form.querySelectorAll('[data-param]')){const key=el.dataset.param,value=valueOf(el,p.parameters.properties[key]);if(value===undefined)delete b.parameters[key];else b.parameters[key]=value;}
 if(b.scope==='personal'){if($('editTrigger')?.value==='manual')b.trigger='manual';else delete b.trigger;b.required=$('editRequired').checked;p.permissions=automaticSkillPermissions(p,b);
 b.core_context={};for(const el of form.querySelectorAll('[data-core-output]:checked'))(b.core_context[el.dataset.coreOutput]||=[]).push(el.dataset.coreStage);if(!Object.keys(b.core_context).length)delete b.core_context;

 configureResult(p,$('requireArtifacts')?.checked??requiresArtifacts(p));}

 return {binding:b,plugin:p};}
async function applyEditor(){try{if(!$('editorForm').reportValidity())throw Error('请补齐配置中的必填项。');if(pendingAddition)return await confirmAddition();const {binding:b,plugin:p}=captureEditor(),next=clone(draft);if(b.scope==='personal'){// Isolate descriptor edits when older configurations share one descriptor across instances.
 if(next.bindings.filter(v=>v.plugin_id===p.id).length>1){p.id=uid('personal.skill-');b.plugin_id=p.id;next.plugins.push(p);}else next.plugins=next.plugins.map(v=>v.id===p.id?p:v);next.bindings=next.bindings.map(v=>v.id===b.id?b:v);
 }else{const original=model.base_bundle.bindings.find(v=>v.id===b.id),parameters={};for(const [key,value]of Object.entries(b.parameters))if(JSON.stringify(value)!==JSON.stringify(original.parameters[key]))parameters[key]=value;next.overrides[b.id]={parameters,...(!b.required?{disabled:!$('teamEnabled').checked}:{})};}
 await commit(next,b.id);$('additionDialog').close();message('已应用到个人草稿，保存后用于新需求。');}catch(error){localError('editorError',error.message);throw error;}}
function removeEditorField(e){const change=e.target.closest('[data-change-input]');if(change){run(()=>openInputDependency(change.dataset.changeInput),'editorError');return;}const button=e.target.closest('[data-delete-input]');if(!button)return;run(()=>{editor=captureEditor();const key=button.dataset.deleteInput;delete editor.plugin.inputs.properties[key];if(editor.plugin.inputs.required)editor.plugin.inputs.required=editor.plugin.inputs.required.filter(k=>k!==key);delete editor.binding.inputs[key];editorDirty=true;drawEditor();availability();},'editorError');}
$('additionEditor').addEventListener('click',removeEditorField);
function additionSteps(stage){
 const previewSteps=clone(steps());
 if(stage){
  const side=stage.before?'before':'after',anchor=stage[side];
  const personalIds=new Set(draft.stages.map(s=>s.id));
  const siblings=previewSteps.filter(s=>personalIds.has(s.id)&&s[side]===anchor);
  const index=siblings.length?previewSteps.findIndex(s=>s.id===siblings.at(-1).id)+1:side==='before'?previewSteps.findIndex(s=>s.stage===anchor.split('.')[0]):previewSteps.findIndex(s=>s.id===anchor)+1;
  previewSteps.splice(index,0,{...stage,kind:'slot',stage:'custom',independent:true,allow_code_writes:false});
 }
 return previewSteps;
}
function openAddition(p,b,next,stage=null){
 pendingAddition={next,stage,steps:additionSteps(stage)};editor={plugin:p,binding:b};editorDirty=false;
 $('picker').close();$('additionTitle').textContent='配置并添加插件';drawEditor();$('additionDialog').showModal();
}
async function confirmAddition(){
 const {binding:b,plugin:p}=captureEditor(),next=clone(pendingAddition.next);
 const missing=(p.inputs.required||[]).filter(key=>!Object.hasOwn(b.inputs,key));
 if(missing.length)throw Error('请为必填材料「'+missing.join('、')+'」选择来源。');
 next.plugins.push(p);next.bindings.push(b);
 const preview=await api('preview',{overlay:next,validate_binding:b.id});
 pendingAddition=null;editorDirty=false;$('additionEditor').replaceChildren();$('additionDialog').close();
 await commit(next,b.id,preview);editingWorkflow=true;await showView('flow');message('配置已校验，插件已加入节点。保存并使用后生效；后续点击「配置」可再次打开弹窗。');
}
$('additionDialog').addEventListener('cancel',e=>{if(busy)e.preventDefault();});
$('additionDialog').addEventListener('close',()=>{
 pendingAddition=null;editor=null;editorDirty=false;$('additionEditor').replaceChildren();availability();
});
function renderPicker(){
 const entries=registrationList().filter(item=>registrationFits(item,pickerStep())),official=pickerCatalog().filter(item=>pluginFits(item.plugin,pickerStep())),q=$('pickerSearch').value.trim().toLowerCase();
 if(!entries.some(item=>item.id===pickId)&&!official.some(item=>'builtin:'+item.plugin.id===pickId))pickId='';
 $('pickerSearchBox').hidden=pickMode==='stage';$('pickList').hidden=pickMode==='stage';$('addConfirm').hidden=pickMode!=='stage';
 $('stagePlugin').innerHTML='<option value="">先创建空节点，之后再添加插件</option>'+(official.length?'<optgroup label="官方插件">'+official.map(item=>`<option value="builtin:${esc(item.plugin.id)}">${esc(item.label)}</option>`).join('')+'</optgroup>':'')+(entries.length?'<optgroup label="我的本机 Skill">'+entries.map(s=>`<option value="${esc(s.id)}">${esc(s.name)}</option>`).join('')+'</optgroup>':'');$('stagePlugin').value=pickId;
 $('pickList').innerHTML=entries.filter(s=>(s.name+s.id).toLowerCase().includes(q)).map(s=>`<article class="wp-pick-card"><span class="wp-plugin-icon">SK</span><div><h3>${esc(s.name)}</h3><p>${esc(s.description)}</p><span class="wp-badge">本地 Skill · 按 Skill 内容执行</span></div><button type="button" data-pick="${esc(s.id)}">选择并配置</button></article>`).join('')||'<div class="wp-empty"><h3>此位置暂无可用的本机 Skill</h3><p>只显示适用位置和修改权限匹配的 Skill。可接入自己的 Skill，并勾选当前位置。</p></div>';
 if(pickMode!=='stage'){const cards=official.filter(item=>(item.label+item.plugin.id).toLowerCase().includes(q)).map(({plugin:p,detail})=>`<article class="wp-pick-card"><span class="wp-plugin-icon">OH</span><div><h3>${esc(p.name)}</h3><p>${esc(detail)}</p><p>${esc(p.description)}</p>${dependencyNote(p)}<span class="wp-badge">官方插件 · ${esc(positionLabels(p))}</span></div><button type="button" data-builtin="${esc(p.id)}">选择并配置</button></article>`).join('');$('pickList').innerHTML='<h3 class="picker-section-title">官方插件</h3>'+(cards||'<p class="muted">此位置暂无适用的官方插件。</p>')+'<h3 class="picker-section-title">我的本机 Skill</h3>'+$('pickList').innerHTML;}
 renderStagePreview();
}
function renderStagePreview(){const choice=pickerCatalog().find(item=>'builtin:'+item.plugin.id===pickId),official=choice?.plugin,item=official||registrationList().find(s=>s.id===pickId),box=$('stagePluginPreview');if(pickMode==='stage')$('addConfirm').textContent=item?'继续配置插件':'添加独立节点';$('pickerWriteHint').textContent=writeHint(pickerStep(),!official||!!official.permissions.write_project);box.hidden=!item;if(!item)return;box.innerHTML=`${choice?`<p>${esc(choice.detail)}</p>`:''}<p class="muted">${esc(item.description)}</p>${official?dependencyNote(official):''}${official?`<p class="wp-permissions">官方插件 · 适用位置：${esc(positionLabels(official))}</p>`:`<p class="wp-permissions">本机 Skill</p><p class="mono">入口：${esc(item.source.root)} / ${esc(item.source.entry)}</p>`}<p class="muted tiny">下一步配置插件输入和产物要求，校验通过后加入节点。</p>`;}
$('stagePlugin').onchange=()=>{pickId=$('stagePlugin').value;renderStagePreview();};
$('addPosition').onchange=renderPicker;
async function openPicker(mode,slot,id=''){await guardEditor();if(mode!=='stage'&&!steps().some(s=>s.independent))throw Error('请先在三个阶段的前后添加独立节点，再加入插件。');if(mode==='stage'&&!Object.hasOwn(stagePositions,slot))throw Error('请从流程中的添加阶段按钮选择位置。');pickMode=mode;pickStagePosition=mode==='stage'?slot:null;pickId=id;$('pickerForm').reset();$('stageFields').hidden=mode!=='stage';$('stageName').required=mode==='stage';$('positionField').hidden=mode==='stage';$('pickerTitle').textContent=mode==='stage'?'添加独立阶段':'添加插件';$('pickerHint').textContent=mode==='stage'?'执行位置已固定为刚才点击的位置；命名后可选择插件，也可以先创建空节点。':'选择 Skill 后在弹窗内完成配置，校验通过才加入所选位置。';$('addConfirm').textContent=mode==='stage'?'添加独立节点':'添加到流程';$('addPosition').innerHTML=steps().filter(s=>s.independent).map(s=>`<option value="${esc(s.id)}">${esc(stepName(s))}</option>`).join('');if(mode==='stage')$('stageAfter').textContent=stagePositions[pickStagePosition];else if(slot)$('addPosition').value=slot;localError('pickError','');renderPicker();$('picker').showModal();}
async function addPickedPlugin(){const official=builtinCatalog().find(p=>'builtin:'+p.id===pickId),found=registrationList().find(s=>s.id===pickId);if(official&&!pluginFits(official,pickerStep()))throw Error('这个插件不适用于当前位置或修改权限。');if(pickId&&!found&&!official)throw Error('插件不可用，请重新选择。');if(found&&!registrationFits(found,pickerStep()))throw Error('这个 Skill 不适用于当前位置或修改权限。');if(!found&&!official&&pickMode!=='stage')throw Error('请选择要执行的插件。');const next=clone(draft);let slot=$('addPosition').value;if(pickMode==='stage'){if(!$('stageName').value.trim())throw Error('请填写阶段名称。');slot=uid('custom.personal-');const [side,anchor]=pickStagePosition.split(':');next.stages.push({id:slot,name:$('stageName').value.trim(),[side]:anchor});}
 if(official){await openBuiltin(official.id,slot,next,pickMode==='stage'?next.stages.at(-1):null);return;}
 if(!found){await commit(next);$('picker').close();await showView('flow');message('已添加独立节点。在节点内添加插件后保存。');return;}
 const id=uid('personal.skill-');const p=found.plugin?clone(found.plugin):{name:found.name,description:found.description,version:'local-1',source:{kind:'local',ref:found.id},inputs:object(),parameters:object(),outputs:clone(model.result_output_schema),permissions:{read_project:true,write_project:false,network:false},adapter:{kind:'agent-receipt',version:2,require_artifacts:false}};p.name=found.name;p.description=found.source.description||'';configureResult(p,false);p.id=id;p.slots=[slot];
 const exemplar=[...(effective?.bundle.bindings||[])].find(b=>plugin(b.plugin_id)?.source.kind==='local'&&plugin(b.plugin_id).source.ref===pickId);const b={id:uid('personal.step-'),plugin_id:id,slot,scope:'personal',required:true,parameters:clone(exemplar?.parameters||{}),inputs:clone(exemplar?.inputs||{})};for(const [key,s]of Object.entries(p.parameters.properties||{}))if(b.parameters[key]===undefined&&s.default!==undefined)b.parameters[key]=s.default;for(const key of p.inputs.required||[])if(!b.inputs[key]&&contexts[key]&&contexts[key][1]===p.inputs.properties[key].type)b.inputs[key]={context:key};openAddition(p,b,next,pickMode==='stage'?next.stages.at(-1):null);}
$('pickerForm').onsubmit=e=>{e.preventDefault();run(addPickedPlugin,'pickError');};
async function openRegister(fromPicker){await guardEditor();returnPicker=fromPicker;if(fromPicker)$('picker').close();$('registerForm').reset();$('registerId').value=uid('local-skill-');const suggested=fromPicker?positionOf(pickerStep()):null;$('registerPositions').innerHTML=Object.entries(stagePositions).map(([value,label])=>`<label class="check wp-check-row"><input type="checkbox" name="allowedPosition" value="${esc(value)}" ${value===suggested?'checked':''}>${esc(label)}</label>`).join('');localError('registerError','');$('register').showModal();}
$('selectDirectory').onclick=()=>run(async()=>{const button=$('selectDirectory');button.disabled=true;button.textContent='正在选择…';try{const result=await api('select-directory',{},135000);if(result.path)$('registerPath').value=result.path;}finally{button.disabled=false;button.textContent='选择本地目录';}},'registerError');
$('registerForm').onsubmit=e=>{e.preventDefault();run(async()=>{const id=$('registerId').value.trim();if(Object.hasOwn(model.registrations||{},id))throw Error('这个标识已登记，请直接选择已有 Skill 或使用新标识。');const allowed_positions=[...$('registerPositions').querySelectorAll('input:checked')].map(input=>input.value);if(!allowed_positions.length)throw Error('请至少选择一个适用位置。');await api('register',{id,path:$('registerPath').value.trim(),entry:$('registerEntry').value.trim()||'SKILL.md',allowed_positions});const value=await api('state');model.registrations=value.registrations;renderLibrary();$('register').close();if(returnPicker){pickId=id;renderPicker();$('picker').showModal();}message('已校验并保存本机目录。流程步骤仍需添加并保存。');},'registerError');};
function option(select,value,text){const e=document.createElement('option');e.value=value;e.textContent=text;select.append(e);}
const list=x=>Array.isArray(x)?x:x.teams||x.workflows||[];
async function loadWorkflows(){
 const value=await api('catalog',{endpoint:$('endpoint').value.trim(),team_id:$('team').value});$('workflow').replaceChildren();
 option($('workflow'),'','请选择已启用的流程');let first='';
 for(const w of list(value)){const id=w.workflow_id||w.id,enabled=Number.isInteger(w.adopted_revision)&&w.adopted_revision>0;option($('workflow'),id,(w.name||w.id)+(enabled?' · 已启用 v'+w.adopted_revision:' · 未发布并启用'));$('workflow').lastElementChild.disabled=!enabled;if(enabled&&!first)first=id;}
 $('workflow').value=first;localError('baseError',first?'':'这个团队还没有已启用的流程。请先在平台完成“发布并启用”，然后重新连接平台。');availability();
}
$('loadTeams').onclick=()=>run(async()=>{const value=await api('catalog',{endpoint:$('endpoint').value.trim()});$('team').replaceChildren();for(const t of list(value))option($('team'),t.id,t.name||t.id);if($('team').value)await loadWorkflows();else $('workflow').replaceChildren();},'baseError');$('team').onchange=()=>run(loadWorkflows,'baseError');$('workflow').onchange=availability;
$('bind').onclick=()=>run(async()=>{await cleanForRemote();const value=await api('bind',{endpoint:$('endpoint').value.trim(),team_id:$('team').value,workflow_id:$('workflow').value,overlay:draft});load(value);$('baseDialog').close();await showView('flow');message('已预览团队流程，点击「保存并使用」后生效。');},'baseError');
$('updates').onclick=()=>run(async()=>{await cleanForRemote();if(model.binding?.kind==='catalog'){const source=model.platform_catalog?.installed?.workflows.find(r=>r.entry.digest===model.binding.catalog_digest)?.endpoint;await refreshPlatformCatalog(source||model.platform_catalog?.settings?.endpoint||'');await expandRecommendations();message('官方列表已刷新，选择需要的版本即可使用。');return;}load(await api('sync',{}));message('已获取流程更新并放入草稿，保存后生效。进行中的需求保持原流程。');});
function saveSummaryMarkup(bundle){
 const library=model.workflow_library,workflowName=model.editing_profile?.name||library?.profiles.find(p=>p.id===library.active_id)?.name||'我的工作流';
 const scope=model.scope==='global'?'我的所有项目':model.repo_root?.split('/').filter(Boolean).pop()||'当前项目';
 const scopeNote=model.scope==='global'?'单独配置的项目除外':model.inherits_global||model.restoring_inheritance?'仅保存此项目的差异，其他设置继承全局':'仅在此项目使用';
 const findPlugin=id=>skillPresentation(bundle.plugins.find(p=>p.id===id)),groups=[];
 for(const step of bundle.workflow.steps){
  const bindings=bundle.bindings.filter(b=>b.slot===step.id);
  if(step.kind!=='core'&&!step.independent&&!bindings.length)continue;
  const key=step.independent?step.id:step.stage||step.id;
  if(groups.at(-1)?.key!==key)groups.push({key,custom:!!step.independent,name:step.independent?stepName(step):{propose:'需求确认',apply:'实现与验证',archive:'归档'}[step.stage]||stepName(step),steps:[]});
  groups.at(-1).steps.push({step,bindings});
 }
 const inputText=ref=>{
  if(ref.context)return contexts[ref.context]?.[0]||ref.context;
  if(ref.artifact){const at=ref.artifact.lastIndexOf('.'),producer=bundle.bindings.find(b=>b.id===ref.artifact.slice(0,at));return (findPlugin(producer?.plugin_id)?.name||'前置插件')+' → '+ref.artifact.slice(at+1);}
  if(Object.hasOwn(ref,'literal'))return '自定义内容';
  return ref.file_path?'本地文件路径：'+ref.file_path:ref.directory?'本地目录路径：'+ref.directory:ref.file?'本地文件内容：'+ref.file:'未配置';
 };
 const pluginMarkup=b=>{
  const p=findPlugin(b.plugin_id);if(!p)return '';
  const targets=[...new Set(Object.values(b.core_context||{}).flat())].map(stage=>({propose:'需求确认',apply:'实现与验证',archive:'归档'}[stage]||stage));
  const inputs=Object.entries(b.inputs||{}).map(([key,ref])=>`<div><dt>${esc(ref.directory?'目录':ref.file_path||ref.file?'文件':p.inputs.properties[key]?.title||'输入')}</dt><dd>${esc(inputText(ref))}</dd></div>`).join('');
  return `<article class="save-plugin"><div class="save-plugin-heading"><h4>${esc(p.name)}</h4><span class="save-rule ${b.required?'save-rule-pause':''}">${triggerLabel(b)}</span></div><div class="save-plugin-meta"><span>${receiptPlugin(p)?requiresArtifacts(p)?'必须生成文件或目录':'产物可选':'按插件约定产出'}</span>${draft.overrides[b.id]?.parameters&&Object.keys(draft.overrides[b.id].parameters).length?'<span>个人参数</span>':''}</div>${inputs?'<details class="save-material-details"><summary>查看输入材料 · '+Object.keys(b.inputs).length+' 项</summary><dl class="save-inputs">'+inputs+'</dl></details>':''}${targets.length?'<p class="save-output-target">产物供后续参考：'+esc(targets.join('、'))+'</p>':''}</article>`;
 };
 const timeline=groups.map((group,index)=>{
  const content=group.steps.map(({step,bindings})=>step.kind==='core'?(group.steps.length===1&&stepName(step)===group.name?'':`<span class="save-core-step">${esc(stepName(step))}</span>`):bindings.length?`<div class="save-slot">${!group.custom?'<p class="save-slot-name">'+esc(stepName(step))+'</p>':''}${bindings.map(pluginMarkup).join('')}</div>`:'<p class="save-no-input">此节点尚未添加插件</p>').join('');
  return `<li class="save-stage ${group.custom?'save-stage-custom':''}"><span class="save-stage-number">${String(index+1).padStart(2,'0')}</span><div class="save-stage-content"><header><h3>${esc(group.name)}</h3><span>${group.custom?'自定义节点':'核心流程'}</span></header><div class="save-stage-body">${content}</div></div></li>`;
 }).join('');
 const disabled=Object.entries(draft.overrides).filter(([,o])=>o.disabled).map(([id])=>{const b=model.base_bundle?.bindings.find(b=>b.id===id);return plugin(b?.plugin_id)?.name||id;});
 return `<section class="save-overview"><div class="save-overview-title"><h3>${esc(workflowName)}</h3><span>即将启用</span></div><p class="save-scope"><strong>适用于 ${esc(scope)}</strong><span>${esc(scopeNote)}</span></p><p class="save-base">基础流程：${esc($('baseName').textContent)}</p></section><div class="save-order-heading"><h3>保存后的执行顺序</h3><span>${groups.filter(g=>g.custom).length} 个自定义节点 · ${bundle.bindings.length} 个插件</span></div><ol class="save-timeline">${timeline}</ol>${disabled.length?'<div class="save-disabled"><strong>停用的插件</strong><p>'+disabled.map(esc).join('、')+'</p></div>':''}<p class="save-effect-note">保存后用于新需求；进行中的需求继续原流程。此操作只保存配置，不会执行插件。</p>`;
}
$('saveBtn').onclick=()=>run(async()=>{if(jsonDirty)throw Error('请先校验并应用高级配置。');if(editorDirty)await applyEditor();const validated=await api('preview',{overlay:draft});$('saveSummary').innerHTML=saveSummaryMarkup(validated.bundle);localError('saveError','');$('saveDialog').showModal();});
$('saveConfirm').onclick=()=>run(async()=>{load(await api('save',{overlay:draft}));$('saveDialog').close();message('已保存并使用。新需求使用此配置，进行中的需求保持原流程。');},'saveError');
$('discardBtn').onclick=()=>{$('discardDialog').showModal();};$('discardConfirm').onclick=()=>run(async()=>{load(await api('state'));$('discardDialog').close();await showView('flow');message('已恢复上次保存的配置。');},'discardError');
$('restoreBtn').onclick=()=>run(async()=>{await guardEditor();$('confirmDialog').showModal();});$('restoreConfirm').onclick=()=>run(async()=>{await commit(empty(),null);$('confirmDialog').close();message('已从草稿中清空自定义节点和插件。点击「保存并使用」后生效；也可撤销修改。');});
$('applyJson').onclick=()=>run(async()=>{if(editorDirty)throw Error('请先保存或撤销右侧修改。');await commit(JSON.parse($('overlay').value));message('完整个人配置已校验并应用到草稿。');});
$('flowNav').onclick=()=>run(async()=>{await guardEditor();editingWorkflow=false;await showView('flow');});$('libraryNav').onclick=()=>run(()=>showView('library'));$('registerBtn').onclick=()=>run(()=>openRegister(false));$('pickerRegister').onclick=()=>run(()=>openRegister(true));$('changeBase').onclick=()=>run(expandRecommendations);$('overlay').oninput=()=>{jsonDirty=true;availability();};$('cancelJson').onclick=()=>{jsonDirty=false;$('overlay').value=JSON.stringify(draft,null,2);availability();};$('endpoint').oninput=()=>{$('team').replaceChildren();$('workflow').replaceChildren();availability();};$('librarySearch').oninput=renderLibrary;$('librarySource').onchange=renderLibrary;$('pickerSearch').oninput=renderPicker;
 document.addEventListener('click',e=>{const pick=e.target.closest('[data-pick]');if(pick){pickId=pick.dataset.pick;$('pickerForm').requestSubmit();return;}const close=e.target.closest('[data-close]');if(close)close.closest('dialog').close();const el=e.target.closest('[data-select],[data-add],[data-stage],[data-pick],[data-use],[data-remove-stage],[data-remove-plugin]');if(!el)return;run(async()=>{if(el.dataset.pick){pickId=el.dataset.pick;return;}await guardEditor();if(el.dataset.removePlugin){await removePlugin(el.dataset.removePlugin);return;}if(el.dataset.select){selected=el.dataset.select;renderFlow();renderInspector();}if(el.dataset.add)await openPicker('skill',el.dataset.add);if(el.dataset.stage)await openPicker('stage',el.dataset.stage);if(el.dataset.use)await openLibraryTarget('local',el.dataset.use);if(el.dataset.removeStage){const id=el.dataset.removeStage;if(draft.bindings.some(b=>b.slot===id))throw Error('请先移除这个阶段中的个人 Skill。');const next=clone(draft);next.stages=next.stages.filter(s=>s.id!==id);await commit(next);}});});

let chosenTemplate=null;

function builtinRef(p){return p?.source.kind==='builtin'?p.source.ref:null;}
function dependencyHint(p){return {'qa-draft':'可独立使用：生成和审查用例，不代表测试执行通过。','qa-final':'QA 草案可选；接口自动化测试必须在本节点之后，使用补强后的自动化用例。','qa-test':'必需前置：QA 用例补强 → 接口自动化测试。不能直接使用草案；还需已有测试环境和本机 loan-auto。'}[builtinRef(p)]||'';}
function dependencyNote(p){const text=dependencyHint(p);return text?`<p class="note wp-dependency"><strong>关联关系：</strong>${esc(text)}</p>`:'';}
function qaFinalSources(b,orderedSteps=editingSteps()){return priorBindings(b,orderedSteps).filter(v=>builtinRef(plugin(v.plugin_id))==='qa-final'&&plugin(v.plugin_id).outputs.required?.includes('automation'));}
function preventDependencyRemoval(id){const dependents=effective.bundle.bindings.filter(b=>b.id!==id&&Object.values(b.inputs||{}).some(ref=>typeof ref.artifact==='string'&&ref.artifact.slice(0,ref.artifact.lastIndexOf('.'))===id));if(dependents.length)throw Error('无法移除：'+dependents.map(b=>'「'+plugin(b.plugin_id).name+'」').join('、')+'仍使用这个节点的结果。请先移除依赖插件或修改其材料来源。');}
function builtinFits(p,slot){return pluginFits(p,steps().find(s=>s.id===slot));}
function builtinCatalog(){return [...new Map((model.official_templates||[]).flatMap(t=>t.plugins).map(p=>[p.id,p])).values(),...platformEntries('plugins').filter(e=>e.downloaded).map(e=>({...e.local_plugin||e.content,id:'catalog.'+e.digest,name:e.name,description:e.description}))];}
function pickerCatalog(){
 const remote=new Map(platformEntries('plugins').filter(e=>e.downloaded).map(e=>['catalog.'+e.digest,e])),unique=new Map();
 for(const p of builtinCatalog()){
  const entry=remote.get(p.id),original=entry?(entry.local_plugin||entry.content):p;
  // Compare executable descriptors, not catalog aliases or directory presentation text.
  const source=['package','installed'].includes(original.source.kind)?{kind:'resource',ref:original.source.ref}:original.source;
  const key=JSON.stringify(catalogComparable({...original,source}));
  if(!unique.has(key))unique.set(key,{plugin:p,identity:original.id,origin:entry?'平台 '+entry.endpoint:'随包内置'});
 }
 const choices=[...unique.values()];
 return choices.map(choice=>{
  const p=choice.plugin,same=choices.filter(item=>item.identity===choice.identity&&item.plugin.version===p.version);
  const sameName=choices.some(item=>item.plugin.name===p.name&&item.identity!==choice.identity);
  const detail=`v${p.version} · ${choice.origin}${sameName?' · '+choice.identity:''}${same.length>1?' · 同版本不同内容 '+(same.indexOf(choice)+1):''}`;
  return {...choice,detail,label:p.name+' · '+detail};
 });
}
async function openBuiltin(id,slot,next=null,stage=null){
 await guardEditor();if(!effective)throw Error('请先选择或同步一套工作流。');
 next=next||clone(draft);
 const source=builtinCatalog().find(p=>p.id===id);if(!source)throw Error('插件不可用，请重新下载或选择。');
 if(builtinRef(source)==='qa-test'&&!effective.bundle.bindings.some(b=>builtinRef(plugin(b.plugin_id))==='qa-final'))throw Error('无法添加接口自动化测试：请先添加「QA 用例补强」，再把接口自动化测试放在它后面。QA 用例草案不能替代补强。');
 slot=slot||steps().find(s=>builtinFits(source,s.id))?.id;
 if(!slot||!(stage?pluginFits(source,{...stage,id:null,independent:true}):builtinFits(source,slot)))throw Error('请先添加一个允许此插件执行的独立节点。适用位置：'+positionLabels(source));
 const p=clone(source),inputs={},parameters={};
 for(const [key,schema]of Object.entries(p.inputs.properties||{})){if(contexts[key]&&contexts[key][1]===schema.type)inputs[key]={context:key};else if(schema.default!==undefined)inputs[key]={literal:clone(schema.default)};}
 for(const [key,schema]of Object.entries(p.parameters.properties||{}))if(schema.default!==undefined)parameters[key]=clone(schema.default);
 const b={id:uid('personal.step-'),plugin_id:uid('personal.skill-'),slot,scope:'personal',required:true,inputs,parameters};
 const prior=priorBindings(b,additionSteps(stage));
 if(p.source.kind==='builtin'&&p.source.ref==='qa-final'){
  const draftSource=prior.filter(v=>plugin(v.plugin_id).source.kind==='builtin'&&plugin(v.plugin_id).source.ref==='qa-draft').at(-1);
  if(draftSource)for(const [key,out]of [['draft_cases','cases'],['draft_automation','automation']])if(plugin(draftSource.plugin_id).outputs.required?.includes(out))inputs[key]={artifact:draftSource.id+'.'+out};
 }
 if(p.source.kind==='builtin'&&(p.inputs.required||[]).includes('automation')){
  const source=qaFinalSources(b,additionSteps(stage)).at(-1);
  if(!source)throw Error('无法添加接口自动化测试：当前位置之前没有「QA 用例补强」。请先在实现与验证后添加 QA 用例补强，再把接口自动化测试放在它后面。QA 用例草案不能替代补强。');
  inputs.automation={artifact:source.id+'.automation'};
 }
 p.id=b.plugin_id;p.slots=[slot];openAddition(p,b,next,stage);
}

document.addEventListener('click',e=>{const item=e.target.closest('[data-builtin]');if(item)run(()=>item.closest('#library')?openLibraryTarget('builtin',item.dataset.builtin):openBuiltin(item.dataset.builtin,$('picker').open?$('addPosition').value:null),$('picker').open?'pickError':undefined);});

let platformCatalog={plugins:[],workflows:[],errors:[],configured:false},platformEndpoint='';
function catalogComparable(value){if(Array.isArray(value))return value.map(catalogComparable);if(value&&typeof value==='object')return Object.fromEntries(Object.keys(value).sort().map(k=>[k,catalogComparable(value[k])]));return value;}
function platformEntries(kind){
 const entries=new Map(),key=e=>[e.endpoint,e.id,e.version].join('|');
 for(const record of model.platform_catalog?.installed?.[kind]||[])entries.set(key({...record.entry,endpoint:record.endpoint}),{...record.entry,downloaded:true,endpoint:record.endpoint,installations:record.installations||[],local_plugin:record.installations?.[0]?.plugin});
 if(kind==='plugins')for(const record of model.platform_catalog?.installed?.workflows||[])for(const item of record.installations||[]){
  const entry={...item.plugin,id:item.id,digest:'installed.'+(item.digest||item.id),content:item.plugin,endpoint:record.endpoint,downloaded:true,embedded:true,local_plugin:item.plugin,installations:[item]};
  if(!entries.has(key(entry)))entries.set(key(entry),entry);
 }
 for(const remote of platformCatalog[kind]||[]){
  const entry={...remote,endpoint:platformEndpoint};
  const bundled=kind==='plugins'&&(model.bundled_plugin_installations||[]).find(item=>JSON.stringify(catalogComparable(item.plugin))===JSON.stringify(catalogComparable(entry.content)));
  const previous=entries.get(key(entry))||(bundled?{digest:entry.digest,local_plugin:bundled.plugin,installations:[bundled]}:null);
  const samePlugin=previous?.embedded&&JSON.stringify(catalogComparable({...entry.content,source:null}))===JSON.stringify(catalogComparable({...previous.local_plugin,source:null}))&&entry.content.source.ref===previous.local_plugin.source.ref;
  const downloaded=!!previous&&(previous.digest===entry.digest||samePlugin);
  entries.set(key(entry),{...entry,downloaded,updateAvailable:!!previous&&!downloaded,installations:previous?.installations||[],local_plugin:downloaded?previous.local_plugin:null});
 }
 return [...entries.values()];
}
function installationMarkup(entry){
 const items=entry.installations||[];
 if(!items.length)return '';
 return `<details class="installation-details"><summary>安装详情 · ${items.length} 个插件</summary><ul>${items.map(item=>`<li><strong>${esc(item.plugin?.name||item.id)}</strong><span class="muted tiny">${esc(item.id)} · ${esc(item.version)}</span><code class="installation-directory">${esc(item.directory)}</code></li>`).join('')}</ul></details>`;
}
function pluginUsePositions(p){
 const positions=[];
 const workflows=[...(model.platform_catalog?.installed?.workflows||[]).map(r=>r.entry.content),...(model.official_templates||[])];
 for(const flow of workflows)for(const b of flow.bindings||[]){if(b.plugin_id!==p.id)continue;const stage=(flow.stages||[]).find(s=>s.id===b.slot);if(stage)positions.push(stagePositions[positionOf(stage)]||stage.name);}
 return [...new Set(positions)].join('、')||(p.source?.kind==='builtin'?positionLabels(p):'添加时选择执行节点');
}
function officialPluginCard(p,{badge='官方插件',buttons='',installations=[]}={}){
 const labels={spec:'需求规格',tasks:'任务清单',reports:'前置检查报告',feature:'当前需求',code:'代码变更',verify_report:'验证报告',environment:'测试环境',automation:'自动化用例',manual_results:'人工验收结果'};
 const inputs=(p.inputs?.required||[]).map(k=>p.inputs.properties?.[k]?.title||labels[k]||'项目材料');
 const needs=[...new Set(inputs)].join('、')||'无需额外输入；执行前核实 Skill 所需环境';
 const output=p.adapter?.kind==='agent-receipt'?(p.adapter.require_artifacts?'执行结论，以及实际文件或目录':'执行结论；按需附带产物'):(p.source?.ref==='qa-test'?'测试结果与执行报告':'测试用例与后续步骤所需材料');
 return `<article class="skillcard skillcard-official"><div class="skillcard-top"><span class="pill">${esc(badge)}</span><span class="muted tiny">v${esc(p.version)}</span></div><h3>${esc(p.name)}</h3><p class="skill-description">${esc(p.description||'尚未提供用途说明。请先查看插件说明，确认用途后再添加。')}</p><dl class="plugin-purpose"><div><dt>执行位置</dt><dd>${esc(pluginUsePositions(p))}</dd></div><div><dt>需要材料</dt><dd>${esc(needs)}</dd></div><div><dt>执行结果</dt><dd>${esc(output)}</dd></div></dl>${installationMarkup({installations})}<div class="cardfoot">${buttons}</div></article>`;
}

function catalogStatus(entry){if(entry.downloaded&&entry.content?.source?.kind==='builtin')return '已内置';return entry.updateAvailable?'已安装 · 同版本有更新':entry.downloaded?'已安装':'使用时自动下载安装';}
function catalogDownloadButton(kind,entry){if(entry.downloaded&&entry.content?.source?.kind==='builtin')return '';return `<button class="small" data-catalog-download="${kind}" data-catalog-digest="${esc(entry.digest)}">${entry.updateAvailable?'更新下载（同版本）':entry.downloaded?'已安装 · 重新下载':'下载插件'+(kind==='workflows'?'资源':'')}</button>`;}
function platformCards(kind,q=''){
 const items=platformEntries(kind).filter(e=>(e.name+e.description+e.id).toLowerCase().includes(q));
 return items.map(e=>officialPluginCard({...e.content,name:e.name,description:e.description||e.content?.description,version:e.version},{badge:'官方 · '+catalogStatus(e),installations:e.installations||[],buttons:(e.embedded?'':catalogDownloadButton(kind,e))+`<button class="small" data-catalog-use="${kind}" data-catalog-digest="${esc(e.digest)}" ${kind==='plugins'&&!libraryTargets().length?'disabled':''}>${kind==='plugins'?(libraryTargets().length?'添加到工作流 →':'先创建或应用工作流'):'应用此工作流'}</button>`})).join('')||(q?'':'<p class="muted">'+(platformCatalog.errors.some(e=>e.kind===kind)?'平台暂不可用；已下载内容与内置内容仍可使用。':platformCatalog.configured?'平台暂无此类内容。':'官方目录由当前环境配置，内容可自动更新。')+'</p>');
}
function confirmCatalogUpdate(entry){return !entry.updateAvailable||window.confirm('插件或工作流 '+entry.name+' 的 '+entry.version+' 版本内容已更新。将下载并替换本机当前安装记录，旧副本保留，已有工作流和运行中的任务继续使用原资源。是否继续？');}
function installationMessage(result){const value=result.installation_result||result;return (value.updated?'同版本更新已安装':value.downloaded?'下载并安装完成':'已使用本机安装')+(value.installations?.some(i=>i.repaired)?'（已修复缺失或损坏的文件）':'')+'。版本 '+value.version+'。安装目录可在官方列表查看。';}
async function downloadCatalogEntry(kind,entry){
 if(!entry)throw Error('目录条目已变化，请刷新后重新选择。');
 if(!confirmCatalogUpdate(entry))return;
 const result=await api('catalog-download',{...catalogIdentity(entry),kind},25000);
 model.platform_catalog.installed=result.installed;delete model.platform_catalog.error;renderLibrary();renderWorkflowHome();renderPlatformStatus();message(installationMessage(result));
}
document.addEventListener('click',e=>{const item=e.target.closest('[data-catalog-download]');if(item)run(()=>downloadCatalogEntry(item.dataset.catalogDownload,platformEntries(item.dataset.catalogDownload).find(v=>v.digest===item.dataset.catalogDigest)));});

function renderPlatformStatus(){const error=model.platform_catalog?.error;$('platformCatalogStatus').textContent=error?'本机下载记录异常：'+error:platformCatalog.errors.length?platformCatalog.errors.map(e=>(e.kind==='plugins'?'插件目录':'工作流目录')+'：'+e.message).join('；'):platformCatalog.configured?'官方目录已同步；使用时自动补齐资源，已有工作流保持原版本。':'当前环境未配置官方目录，内置内容可直接使用。';}
let platformRefreshing=false;
const presentationDefaults={workflow_heading:'官方工作流',workflow_description:'从现成组合开始，了解执行过程后应用为自己的方案。',plugin_heading:'插件库',plugin_description:'集中管理你的 Skill，按需配置到工作流节点。',notice:''};
function renderPresentation(value={}){for(const [key,id]of Object.entries({workflow_heading:'officialHeading',workflow_description:'officialDescription',plugin_heading:'libraryTitle',plugin_description:'libraryDescription',notice:'platformNotice'})){if($(id))$(id).textContent=value[key]??presentationDefaults[key];}if($('platformNotice'))$('platformNotice').hidden=!value.notice;}
async function refreshPlatformCatalog(endpoint){
 if(platformRefreshing)return;platformRefreshing=true;
 try{const sameEndpoint=platformEndpoint===endpoint;platformEndpoint=endpoint;$('platformCatalogStatus').textContent='正在获取官方内容…';const next=await api('platform-catalog',{endpoint},25000);
 // Retain the last browsable directory on a transient network failure; use still revalidates the selected release.
 for(const kind of ['plugins','workflows'])if(next.errors.some(e=>e.kind===kind))next[kind]=sameEndpoint?(platformCatalog[kind]||[]):[];
 const changed=!sameEndpoint||JSON.stringify(platformCatalog)!==JSON.stringify(next);platformCatalog=next;renderPlatformStatus();if(changed){renderLibrary();renderWorkflowHome();}
 if(endpoint){try{renderPresentation(await api('platform-presentation',{endpoint}));}catch(_){/* Display content is optional; no execution state changes. */}}else renderPresentation();
 }finally{platformRefreshing=false;}
}
function catalogIdentity(entry){return Object.fromEntries(['endpoint','id','version','digest'].map(key=>[key,entry[key]]));}
async function ensureCatalogEntry(kind,entry){
 if(!entry)throw Error('目录条目已变化，请刷新后重新选择。');
 if(!confirmCatalogUpdate(entry))return null;
 if(kind==='plugins'&&entry.downloaded&&entry.local_plugin)return {downloaded:false,version:entry.version,installations:entry.installations};
 const result=await api('catalog-use',{endpoint:entry.endpoint,kind,id:entry.id,version:entry.version,digest:entry.digest},25000);
 if(kind==='plugins'){model.platform_catalog.installed=result.installed;renderLibrary();}else load(result);
 return result;
}
document.addEventListener('click',e=>{const item=e.target.closest('[data-catalog-use]');if(!item)return;run(async()=>{const kind=item.dataset.catalogUse,entry=platformEntries(kind).find(v=>v.digest===item.dataset.catalogDigest);if(kind==='workflows'){await applyOfficial('catalog.'+entry.digest);}else{await guardEditor();const result=await ensureCatalogEntry(kind,entry);if(!result)return;message(installationMessage(result));await openLibraryTarget('builtin','catalog.'+entry.digest);}});});
async function refreshOfficialContent(){const endpoint=model.platform_catalog?.settings?.endpoint;if(endpoint&&!busy&&!document.hidden)await refreshPlatformCatalog(endpoint);}
if(typeof setInterval==='function')setInterval(()=>refreshOfficialContent().catch(()=>{}),60000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refreshOfficialContent().catch(()=>{});});

window.addEventListener('beforeunload',e=>{if(dirty||editorDirty||jsonDirty){e.preventDefault();e.returnValue='';}});
$('startBasic').onclick=()=>run(async()=>{await cleanForRemote();load(await api('template',{template_id:'basic',parameters:{},replace_personal:true}));await showView('flow');message('已选好基础研发流程。可以直接「保存并使用」，也可以先添加自己的检查。');});
$('startTeam').onclick=()=>run(async()=>{await cleanForRemote();localError('baseError','');$('baseDialog').showModal();});
$('browseTemplates').onclick=()=>run(expandRecommendations);
$('libraryChoose').onclick=()=>run(()=>showView('flow'));
$('retryConnection').onclick=()=>run(async()=>{const value=await api('state');if(!model.scope){load(value);await showView('flow');}message('已恢复连接。请继续刚才的操作；若刚才正在保存，可撤销草稿并重新读取已保存配置进行核对。');$('connectionError').hidden=true;});
availability();

let librarySelection=null,deleteWorkflowId=null;
function loadedWorkflowId(){return model.editing_profile?.id||model.workflow_library?.active_id||null;}
function libraryTargets(){
 const targets=[...(model.workflow_library?.profiles||[])];
 if(effective?.bundle&&(model.draft_id||model.editing_profile||!model.workflow_library||model.workflow_library.active_id)&&!targets.some(p=>p.id===loadedWorkflowId()))targets.unshift({id:loadedWorkflowId(),name:model.editing_profile?.name||'当前工作流'});
 return targets;
}
async function openLibraryTarget(kind,id){
 await guardEditor();
 const item=kind==='local'?registrationList().find(p=>p.id===id):builtinCatalog().find(p=>p.id===id);
 if(!item)throw Error('插件不可用，请刷新后重试。');
 librarySelection={kind,id,item,view:null,useCurrent:false};
 $('targetPluginName').textContent=item.name;
 $('targetWorkflow').innerHTML='<option value="">请选择要添加到的工作流</option>'+libraryTargets().map(p=>`<option value="${esc(p.id)}">${esc(p.name)}${p.id===loadedWorkflowId()&&dirty?' · 编辑中草稿':p.id===model.workflow_library?.active_id?' · 当前使用':''}</option>`).join('');
 resetTargetNodes();localError('targetError','');$('pluginTargetDialog').showModal();
}
function resetTargetNodes(){
 if(librarySelection)librarySelection.view=null;
 $('targetNodeFields').hidden=true;$('targetNode').disabled=true;$('targetNode').innerHTML='';
 $('targetContinue').disabled=false;$('targetContinue').textContent='选择执行节点';localError('targetError','');
}
$('targetWorkflow').onchange=resetTargetNodes;
function targetSlots(selection){
 const view=selection.view;
 return view.bundle.workflow.steps.filter(step=>selection.kind==='local'
  ?registrationFits({source:view.registrations?.[selection.id]||{allowed_positions:[]}},step)
  :pluginFits(selection.item,step,view,view.overlay));
}
async function loadTargetForEditing(){
 if(!librarySelection.useCurrent){await cleanForRemote();load(librarySelection.view);librarySelection.useCurrent=true;}
}
$('pluginTargetForm').onsubmit=e=>{e.preventDefault();run(async()=>{
 if(!librarySelection)throw Error('请重新选择插件。');
 if(!librarySelection.view){
  const id=$('targetWorkflow').value;if(!libraryTargets().some(p=>p.id===id))throw Error('请选择工作流。');
  const same=id===loadedWorkflowId()&&!!effective?.bundle;
  if(!same)await cleanForRemote();
  const view=same?{...model,...effective,overlay:clone(draft)}:await api('profile-open',{profile_id:id});
  librarySelection.view=view;librarySelection.useCurrent=same;
  const slots=targetSlots(librarySelection);
  $('targetNodeFields').hidden=false;$('targetNode').disabled=!slots.length;
  $('targetNode').innerHTML='<option value="">请选择执行节点</option>'+slots.map(step=>`<option value="${esc(step.id)}">${esc(stepName(step))} · ${esc(stagePositions[positionOf(step)]||'自定义节点')}</option>`).join('');
  $('targetNoNodes').hidden=!!slots.length;$('targetContinue').disabled=!slots.length;$('targetContinue').textContent='继续配置插件';return;
 }
 const slot=$('targetNode').value;if(!targetSlots(librarySelection).some(s=>s.id===slot))throw Error('请选择适用的执行节点。');
 await loadTargetForEditing();
 if(librarySelection.kind==='local'){await openPicker('skill',slot,librarySelection.id);await addPickedPlugin();}
 else await openBuiltin(librarySelection.id,slot);
 $('pluginTargetDialog').close();
},'targetError');};
$('targetEditWorkflow').onclick=()=>run(async()=>{await loadTargetForEditing();$('pluginTargetDialog').close();editingWorkflow=true;await showView('flow');message('请在需要的执行位置添加独立节点，再从节点内添加插件。');},'targetError');
$('pluginTargetDialog').addEventListener('cancel',e=>{if(busy)e.preventDefault();});
$('pluginTargetDialog').addEventListener('close',()=>{librarySelection=null;});
function openDeleteWorkflow(id){
 const workflow=model.workflow_library?.profiles.find(p=>p.id===id);
 if(!workflow)throw Error('工作流不存在，请刷新后重试。');
 const active=(model.workflow_directory?.profiles||[]).find(p=>p.id===id&&p.repo_root===model.repo_root)?.active;
 $('deleteWorkflowHint').textContent=(active?'删除后，此范围的新需求使用原生流程。':'删除此方案不会启用其他工作流。')+'已有需求、执行记录和本机 Skill 文件保留。';
 $('deleteWorkflowConfirm').disabled=false;
 $('deleteWorkflowConfirm').textContent='确认删除';
 deleteWorkflowId=id;$('deleteWorkflowName').textContent=workflow.name;localError('deleteWorkflowError','');$('deleteWorkflowDialog').showModal();
}
$('deleteWorkflowConfirm').onclick=()=>run(async()=>{
 await cleanForRemote();
 const result=await api('profile-delete',{profile_id:deleteWorkflowId});
 load(result);$('deleteWorkflowDialog').close();editingWorkflow=false;await showView('flow');message('工作流已删除，已有需求和执行记录保留。');
},'deleteWorkflowError');
$('deleteWorkflowDialog').addEventListener('cancel',e=>{if(busy)e.preventDefault();});

function workflowName(base){const names=new Set((model.workflow_library?.profiles||[]).map(p=>p.name));let value=base,index=2;while(names.has(value))value=base+' '+index++;return value;}
function officialChoices(){
 const remote=platformEntries('workflows'),remoteIds=new Set(remote.map(e=>e.id)),workflow=(model.official_templates||[]).find(t=>t.id==='basic')?.workflow;
 const choices=[...(model.official_templates||[]).filter(t=>t.id!=='qa-design'&&!remoteIds.has(t.id)),...remote.map(e=>({...e.content,id:'catalog.'+e.digest,name:e.name,description:e.description,version:e.version,platform_entry:e,workflow}))];
 const priority=t=>(t.platform_entry?.id||t.id)==='basic'?0:1;
 return choices.sort((a,b)=>priority(a)-priority(b));
}
async function applyOfficial(id){
 await cleanForRemote();
 if(model.scope!=='global')load(await api('scope',{scope:'global'}));
 const template=officialChoices().find(t=>t.id===id);
 if(!template)throw Error('模板不存在，请刷新列表。');
 if(template.platform_entry){const result=await ensureCatalogEntry('workflows',template.platform_entry);if(!result)return;editingWorkflow=false;await showView('flow');message(installationMessage(result)+' 已应用工作流；执行时缺配置会暂停提示，补齐后继续。');}else await activateOfficial(template,{});
}
async function activateOfficial(template,parameters){
 load(await api('profile-apply-template',{template_id:template.id,parameters}));
 editingWorkflow=false;await showView('flow');
 message('已复制到「我的工作流」并设为当前使用，新需求将使用此方案。');
}
async function toggleWorkflow(input){
 const card=input.closest('[data-workflow-repo]'),checked=input.checked;
 const profile=(model.workflow_directory?.profiles||[]).find(p=>p.id===input.dataset.profileToggle&&p.repo_root===card.dataset.workflowRepo);
 if(busy||!profile){input.checked=!!profile?.active;return;}
 await run(async()=>{
  try{
   await cleanForRemote();
   input.disabled=true;
   load(await api('execution-policy',{target:{scope:profile.scope,repo_root:profile.repo_root},mode:checked?'workflow':'native',profile_id:profile.id,state_revision:profile.state_revision}));
   message(checked?'已启用。同一目录的其他方案已停用，仅影响新需求。':'已停用，此范围的新需求使用原生流程。');
  }finally{renderWorkflowHome();}
 });
}
$('workflowHome').addEventListener('change',e=>{if(e.target.matches('[data-profile-toggle]'))toggleWorkflow(e.target);});
function renderWorkflowHome(){
 const library=model.workflow_library||{profiles:[],active_id:null};
 const all=model.workflow_directory?.profiles||library.profiles.map(p=>({...p,repo_root:model.repo_root,scope:model.scope,active:p.id===library.active_id}));
 $('workflowUsageSummary').textContent=all.some(p=>p.active)?'已启用 '+all.filter(p=>p.active).length+' 套 · 不同目录可同时使用，同一目录自动替换。':'未启用工作流 · 新需求使用 HelixHarness 原生流程。';
 $('myWorkflows').innerHTML=all.map(p=>`<article data-profile-view="${esc(p.id)}" data-workflow-repo="${esc(p.repo_root)}" data-workflow-scope="${esc(p.scope)}" class="workflow-card saved-workflow ${p.active?'is-current':''}">
 <div class="saved-workflow-heading"><h3><button type="button" class="workflow-title" data-profile-view="${esc(p.id)}" aria-label="查看 ${esc(p.name)} 的配置">${esc(p.name)}</button></h3><label class="workflow-use-toggle"><input type="checkbox" data-profile-toggle="${esc(p.id)}" aria-label="使用 ${esc(p.name)}" ${p.active?'checked':''}><span>使用</span></label></div>
 <div class="saved-workflow-scope"><span class="workflow-scope-tag">${p.scope==='global'?'全局':'项目'}</span><span title="${esc(p.repo_root)}">${p.scope==='global'?'未单独配置的项目':esc(p.repo_root)}</span></div>
 <p class="saved-workflow-description">${esc(p.description||'个人工作流，可配置节点和插件。')}</p>
 <div class="workflow-card-actions"><button class="quiet" data-profile-edit="${esc(p.id)}">编辑</button><button class="quiet" data-profile-check="${esc(p.id)}">快速验证</button><button class="quiet" data-profile-copy="${esc(p.id)}">复制</button>${p.scope==='project'?`<button class="quiet" data-profile-executions="${esc(p.id)}">执行记录</button>`:''}<button class="quiet danger workflow-delete" data-profile-delete="${esc(p.id)}">删除</button></div></article>`).join('')||'<div class="workflow-empty"><h3>还没有个人工作流</h3><p>从下方官方组合开始，或点击「新增工作流」创建自己的方案。</p></div>';
 $('workflowConfigNotice').hidden=!model.error;
 const currentName=library.profiles.find(p=>p.id===library.active_id)?.name;
 $('workflowConfigSummary').textContent=(currentName?'「'+currentName+'」':'当前范围的工作流')+'配置暂不可用';
 $('workflowConfigDetails').textContent=model.error||'';
 const hasDraft=dirty||editorDirty||jsonDirty;
 $('workflowDraftNotice').hidden=!hasDraft;
 $('workflowDraftNotice').innerHTML=hasDraft?`<div class="workflow-draft"><span>有未保存的流程草稿${model.editing_profile?'：'+esc(model.editing_profile.name):''}</span><button id="continueWorkflow">继续编辑</button></div>`:'';
 if(hasDraft)$('continueWorkflow').onclick=()=>run(async()=>{editingWorkflow=true;await showView('flow');});
 $('officialWorkflows').innerHTML=officialChoices().map(t=>`<article class="workflow-card official-card"><div class="workflow-card-top"><span class="pill">HelixHarness 官方</span><span class="muted tiny">${t.platform_entry?'版本 '+esc(t.version)+' · '+catalogStatus(t.platform_entry):t.stages.length?'＋ '+t.stages.length+' 个独立阶段':'核心三阶段'}</span></div><h3>${esc(t.name)}</h3><p>${esc(t.description)}</p>${t.platform_entry?installationMarkup(t.platform_entry):''}<div class="workflow-card-actions">${t.platform_entry?catalogDownloadButton('workflows',t.platform_entry):''}<button class="wp-primary primary" data-official-apply="${esc(t.id)}">应用此工作流</button><button data-official-detail="${esc(t.id)}">查看工作流 →</button></div><small class="muted">复制到「我的工作流」并设为当前使用</small></article>`).join('');
}
function templateFields(t){return (t?.bindings||[]).map(b=>{const p=t.plugins.find(p=>p.id===b.plugin_id);if(p.source?.kind==='builtin'&&p.source.ref==='qa-test')return '<p class="note">默认包含 QA 执行。执行时若缺少测试环境或工具目录，会暂停并提示补齐；补齐后继续，不会自动跳过。</p>';const fields=Object.entries(p.parameters.properties).map(([key,schema])=>field(key,{...schema,title:{osim:'测试环境（如 osim123）',loan_auto_root:'本机 loan-auto 工具目录',threads:'测试并发数'}[key]||schema.title,_required:false},b.parameters[key]??schema.default,`data-workflow-binding="${esc(b.id)}" data-workflow-param="${esc(key)}"`)).join('');return fields?`<h3>${esc(p.name)} · 配置（也可在执行时补齐）</h3>${fields}`:'';}).join('');}
function templateParameters(container,t=chosenTemplate){const result={};for(const el of container.querySelectorAll('[data-workflow-param]')){const bid=el.dataset.workflowBinding,key=el.dataset.workflowParam,b=t.bindings.find(b=>b.id===bid),p=t.plugins.find(p=>p.id===b.plugin_id);const value=valueOf(el,p.parameters.properties[key]);if(value!==undefined)(result[bid]||={})[key]=value;}return result;}
function templateWorkflowMarkup(t){
 if(!t.workflow?.steps)throw Error('请重新打开工作流配置页，以加载官方流程节点。');
 const ordered=clone(t.workflow.steps),anchors=new Map();
 for(const stage of t.stages||[]){const side=stage.before?'before':'after',anchor=stage[side],key=side+':'+anchor;
  const index=anchors.has(key)?ordered.findIndex(s=>s.id===anchors.get(key))+1:side==='before'?ordered.findIndex(s=>s.stage===anchor.split('.')[0]):ordered.findIndex(s=>s.id===anchor)+1;
  ordered.splice(index,0,{...stage,kind:'slot',stage:stage.id,independent:true});anchors.set(key,stage.id);
 }
 const pluginCard=b=>{const p=skillPresentation(t.plugins.find(p=>p.id===b.plugin_id),t.registrations||model.registrations);if(!p)return '';
  const rows=(items)=>items.map(([key,value])=>`<div><dt>${esc(key)}</dt><dd>${esc(value!==null&&typeof value==='object'?JSON.stringify(value):value)}</dd></div>`).join('');
  const parameterRows=Object.entries(p.parameters.properties||{}).map(([key,schema])=>[schema.title||parameterHelp[key]?.[0]||key,b.parameters?.[key]??schema.default??(p.parameters.required?.includes(key)||(p.source?.kind==='builtin'&&p.source.ref==='qa-test'&&['osim','loan_auto_root'].includes(key))?'使用时填写':'未设置')]);
  return `<details class="template-plugin"><summary><strong>${esc(p.name)}</strong><span>${triggerLabel(b)} <i>⌄</i></span></summary><div class="template-plugin-config">${p.description?'<p class="skill-description">'+esc(p.description)+'</p>':''}${toolDependencyHint(p)}${pluginConfigurationFields(b,p,{readonly:true,workflow:t,ordered})}${parameterRows.length?'<div class="section"><h3>参数</h3><dl>'+rows(parameterRows)+'</dl></div>':''}</div></details>`;
 };
 const groups=[];
 for(const step of ordered){const key=step.stage;if(groups.at(-1)?.id!==key)groups.push({id:key,name:step.independent?step.name:{propose:'需求确认',apply:'实现与验证',archive:'归档'}[key]||key,steps:[]});groups.at(-1).steps.push(step);}
 return groups.map((group,index)=>`<section class="template-stage"><header><span>${String(index+1).padStart(2,'0')}</span><h3>${esc(group.name)}</h3></header><div>${group.steps.map(step=>step.kind==='core'?`<div class="template-core">${esc(stepName(step))}</div>`:t.bindings.filter(b=>b.slot===step.id).map(b=>`<div class="template-slot"><small>${esc(step.name||names[step.id]||step.id)}</small>${pluginCard(b)}</div>`).join('')).join('')}</div></section>`).join('');
}
async function openProfileView(id,repo){
 const value=await api('profile-view',{profile_id:id,repo_root:repo});
 $('profileViewTitle').textContent=value.profile.name;
 $('profileViewScope').textContent=(value.scope==='global'?'全局默认范围':'适用目录：'+value.repo_root)+' · 已保存配置 · 只读';
 $('profileViewDescription').textContent=value.profile.description||'';
 $('profileViewDetails').innerHTML=templateWorkflowMarkup(value);
 $('profileViewDialog').showModal();
}
function openTemplate(id){
 chosenTemplate=officialChoices().find(t=>t.id===id);if(!chosenTemplate)throw Error('模板不存在，请刷新列表。');
 $('templateTitle').textContent=chosenTemplate.name;$('templateDetails').innerHTML=templateWorkflowMarkup(chosenTemplate);$('templateDialog').showModal();
}
async function openNewWorkflow(source){
 await cleanForRemote();$('newWorkflowForm').reset();$('newWorkflowScope').value='global';$('newWorkflowRepo').value=model.scope==='project'?model.repo_root:'';renderNewWorkflowScope();
 const library=model.workflow_library||{profiles:[]},templates=officialChoices();
 $('newWorkflowSource').innerHTML=(library.profiles.length?'<optgroup label="我的工作流">'+library.profiles.map(p=>`<option value="profile:${esc(p.id)}">${esc(p.name)}</option>`).join('')+'</optgroup>':'')+'<optgroup label="官方工作流">'+templates.map(t=>`<option value="template:${esc(t.id)}">${esc(t.name)}</option>`).join('')+'</optgroup>';
 if(source==='template:qa-design')source='template:qa-full';
 $('newWorkflowSource').value=source||(library.active_id?'profile:'+library.active_id:templates.length?'template:'+templates[0].id:'');
 $('newWorkflowName').value=workflowName('我的新工作流');renderNewWorkflowSource();localError('newWorkflowError','');$('newWorkflowDialog').showModal();
}
function renderNewWorkflowScope(){const project=$('newWorkflowScope').value==='project';$('newWorkflowRepoFields').hidden=!project;$('newWorkflowRepo').required=project;$('newWorkflowScopeHint').textContent=project?'保存并使用后，仅此仓库的新需求使用这套工作流。':'保存并使用后，成为未单独配置仓库的默认工作流。';}
$('newWorkflowScope').onchange=renderNewWorkflowScope;
$('newWorkflowPickRepo').onclick=()=>run(async()=>{const result=await api('select-directory',{},135000);if(result.path)$('newWorkflowRepo').value=result.path;},'newWorkflowError');
function newWorkflowTemplate(){const [kind,id]=$('newWorkflowSource').value.split(':');return kind==='template'?officialChoices().find(t=>t.id===id):null;}
function renderNewWorkflowSource(){const t=newWorkflowTemplate();$('newWorkflowParameters').innerHTML=t?templateFields(t):'<p class="muted tiny">保留原方案的节点、插件和输入输出绑定；创建后可独立修改。</p>';}
$('newWorkflowSource').onchange=renderNewWorkflowSource;
$('newWorkflow').onclick=()=>run(()=>openNewWorkflow());
$('backWorkflows').onclick=()=>run(async()=>{await guardEditor();editingWorkflow=false;await showView('flow');});
$('templateCustomize').onclick=()=>run(async()=>{await cleanForRemote();$('templateDialog').close();await openNewWorkflow('template:'+chosenTemplate.id);});
$('newWorkflowForm').onsubmit=e=>{e.preventDefault();run(async()=>{await cleanForRemote();const [source,selectedId]=$('newWorkflowSource').value.split(':'),t=newWorkflowTemplate(),source_id=t?.id||selectedId;if(t?.platform_entry&&!confirmCatalogUpdate(t.platform_entry))return;load(await api('profile-new',{source:t?.platform_entry?'catalog':source,source_id:t?.platform_entry?.digest||source_id,catalog_entry:t?.platform_entry&&catalogIdentity(t.platform_entry),target:{scope:$('newWorkflowScope').value,repo_root:$('newWorkflowRepo').value.trim()},name:$('newWorkflowName').value.trim(),description:$('newWorkflowDescription').value.trim(),parameters:source==='template'?templateParameters($('newWorkflowParameters'),t):{}}));$('newWorkflowDialog').close();await showView('flow');message('已创建独立草稿。调整后保存并使用，原方案保持不变。');},'newWorkflowError');};
$('workflowHome').addEventListener('click',e=>{if(e.target.closest('.workflow-use-toggle,[data-profile-check]'))return;const el=e.target.closest('[data-profile-view],[data-official-detail],[data-official-apply],[data-profile-edit],[data-profile-copy],[data-profile-delete],[data-profile-executions]');if(!el)return;run(async()=>{
 if(el.dataset.profileView){const card=el.closest('[data-workflow-repo]');await openProfileView(el.dataset.profileView,card.dataset.workflowRepo);return;}
 if(el.dataset.officialApply){await applyOfficial(el.dataset.officialApply);return;}
 if(el.dataset.profileExecutions){executionRepositoryFilter='';executionWorkflowFilter=el.dataset.profileExecutions;renderExecutionFilters();await showView('executions');return;}
 if(el.dataset.officialDetail){openTemplate(el.dataset.officialDetail);return;}await cleanForRemote();
 const card=el.closest('[data-workflow-repo]');
 if(card&&card.dataset.workflowRepo!==model.repo_root)load(await api('scope',{scope:card.dataset.workflowScope,repo_root:card.dataset.workflowRepo}));
 if(el.dataset.profileDelete){openDeleteWorkflow(el.dataset.profileDelete);return;}
 if(el.dataset.profileCopy){await openNewWorkflow('profile:'+el.dataset.profileCopy);return;}
 const id=el.dataset.profileEdit;
 if(el.dataset.profileEdit&&id===model.workflow_library?.active_id){editingWorkflow=true;await showView('flow');return;}
 const candidate=await api('profile-open',{profile_id:id});
 load(candidate);await showView('flow');
});});

run(async()=>{load(await api('state'));await showView('flow');if(initialProject){load(await api('scope',{scope:'project',repo_root:initialProject}));await showView('executions');}const endpoint=model.platform_catalog?.settings?.endpoint;if(endpoint)await refreshPlatformCatalog(endpoint);});
