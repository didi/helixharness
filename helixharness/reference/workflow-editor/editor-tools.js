'use strict';
let editorControlState=null,editorActivity=true,editorStopped=false,editorToolsPending=false,editorSettingsDirty=false;
let editorStatusAt=Date.now(),editorTrialPrompts={},editorLastInteraction=0;
function editorHasDraft(){return !!(dirty||editorDirty||jsonDirty||pendingAddition||editorSettingsDirty);}
async function editorToolAction(fn,errorId='editorSettingsError'){
 if(editorToolsPending)return;
 editorToolsPending=true;localError(errorId,'');
 try{await fn();}catch(error){localError(errorId,error.message);}finally{editorToolsPending=false;}
}
function selectTrialHost(){
 const prompt=editorTrialPrompts[$('workflowTrialHost').value]?.prompt||'';
 $('workflowTrialPrompt').textContent=prompt;
 $('workflowTrialPreview').hidden=!prompt;
 $('copyWorkflowTrial').disabled=!prompt;
 $('copyWorkflowTrial').textContent='复制试跑指令';
}
$('workflowTrialHost').onchange=selectTrialHost;
async function checkSavedWorkflow(repo,id){
 $('workflowCheckResults').innerHTML='';$('workflowTrialSection').hidden=true;localError('workflowCheckError','');
 $('workflowCheckSummary').textContent='正在检查已保存配置…';$('workflowCheckDialog').showModal();
 const result=await api('workflow-check',{repo_root:repo,profile_id:id},30000);
 $('workflowCheckSummary').textContent=(result.passed?'配置检查通过':'配置需要处理')+' · 未执行 Skill';
 $('workflowCheckResults').innerHTML=result.checks.map(c=>`<li class="check-${esc(c.status)}"><strong>${({pass:'✓ ',error:'✕ ',warning:'! ',info:'说明 · '})[c.status]||''}${esc(c.name)}</strong><p>${esc(c.detail)}</p></li>`).join('');
 editorTrialPrompts=result.trial_prompts||{};
 const selector=$('workflowTrialHost'),previous=selector.value;
 selector.replaceChildren(new Option('请选择 Agent',''));
 for(const [host,trial] of Object.entries(editorTrialPrompts))selector.add(new Option(trial.label,host));
 selector.value=editorTrialPrompts[previous]?previous:'';
 selectTrialHost();$('workflowTrialSection').hidden=selector.options.length===1;
}
$('workflowHome').addEventListener('click',e=>{
 const button=e.target.closest('[data-profile-check]');if(!button)return;
 const card=button.closest('[data-workflow-repo]');
 run(()=>checkSavedWorkflow(card.dataset.workflowRepo,button.dataset.profileCheck),'workflowCheckError');
});
$('checkCurrentWorkflow').onclick=()=>run(async()=>{
 if(dirty||editorDirty||jsonDirty||pendingAddition)throw Error('请先保存工作流，再验证实际生效的配置。');
 const id=model.editing_profile?.id||model.workflow_library?.active_id;
 if(!id)throw Error('请先保存一套工作流。');
 await checkSavedWorkflow(model.repo_root,id);
});
$('copyWorkflowTrial').onclick=()=>editorToolAction(async()=>{
 await navigator.clipboard.writeText($('workflowTrialPrompt').textContent);$('copyWorkflowTrial').textContent='已复制，可粘贴到 AI 对话';
},'workflowCheckError');
function renderEditorControls(state){
 editorControlState=state;editorStatusAt=Date.now();
 if(!editorSettingsDirty)$('editorIdleMinutes').value=String(state.settings.idle_minutes);
 $('editorLifecycleStatus').textContent=state.settings.idle_minutes?'空闲 '+state.settings.idle_minutes+' 分钟后关闭':'后台持续运行';
 $('editorDiscardSettings').disabled=!editorSettingsDirty;
 renderEditorServiceNotice();
}
function editorRemainingSeconds(){
 const seconds=editorControlState?.remaining_seconds;
 return seconds===null||seconds===undefined?null:Math.max(0,seconds-Math.floor((Date.now()-editorStatusAt)/1000));
}
function renderEditorServiceNotice(){
 if(editorStopped)return;
 const state=editorControlState;if(!state)return;
 const remaining=editorRemainingSeconds();
 const warning=remaining!==null&&remaining<=60&&!state.protected;
 $('editorNavWarning').hidden=!warning;
 $('editorNavCountdown').textContent=warning?'后台将在 '+remaining+' 秒后关闭':'';
 $('editorServiceNotice').hidden=!warning;
 $('editorServiceNoticeText').textContent=warning?'后台将在 '+remaining+' 秒后关闭。':'';
 $('editorKeepAlive').hidden=!warning;
}
async function editorHeartbeat(active=false){
 if(editorStopped)return;
 const value=await api('editor-heartbeat',{active,dirty:editorHasDraft(),busy:busy});
 renderEditorControls(value);return value;
}
async function openEditorSettings(){
 await showView('preferences');localError('editorSettingsError','');
 await editorHeartbeat(true);renderEditorControls(await api('editor-status'));
}
$('preferencesNav').onclick=()=>run(openEditorSettings);
$('editorIdleMinutes').onchange=()=>{editorSettingsDirty=true;$('editorDiscardSettings').disabled=false;};
$('editorSaveSettings').onclick=()=>editorToolAction(async()=>{
 const state=await api('editor-settings',{settings:{idle_minutes:Number($('editorIdleMinutes').value)}});
 editorSettingsDirty=false;renderEditorControls(state);await editorHeartbeat(true);localError('editorSettingsError','');
});
$('editorDiscardSettings').onclick=()=>{editorSettingsDirty=false;if(editorControlState)renderEditorControls(editorControlState);localError('editorSettingsError','');};
$('editorKeepAlive').onclick=()=>editorToolAction(()=>editorHeartbeat(true));
$('editorNavKeepAlive').onclick=()=>editorToolAction(()=>editorHeartbeat(true));
$('editorStopButton').onclick=()=>{
 localError('editorConfirmError','');
 $('editorConfirmTitle').textContent='关闭后台服务';
 $('editorConfirmText').textContent='已保存工作流与执行记录会保留。下次运行 helix workflow 可重新打开。';
 $('editorConfirmAction').textContent='确认关闭';$('editorConfirmDialog').showModal();
};
function editorClosed(message){
 $('editorNavWarning').hidden=true;
 editorStopped=true;$('connectionError').hidden=true;$('editorServiceNotice').hidden=false;
 $('editorServiceNoticeText').textContent=message;$('editorKeepAlive').hidden=true;
}
$('editorConfirmAction').onclick=()=>editorToolAction(async()=>{
 await editorHeartbeat(true);
 if(editorHasDraft())throw Error('请先保存或撤销未保存的修改。');
 await api('editor-stop',{});$('editorConfirmDialog').close();
 editorClosed('后台服务已关闭。重新运行 helix workflow 即可打开。');
},'editorConfirmError');
// Background polling is deliberately not activity. Only trusted human events extend the idle timer.
for(const type of ['pointerdown','keydown','input','wheel','touchmove'])document.addEventListener(type,event=>{
 if(event.isTrusted){
  editorActivity=true;
  if(Date.now()-editorLastInteraction>1000){editorLastInteraction=Date.now();setTimeout(pollEditorControls,0);}
 }
},{passive:true});
async function pollEditorControls(){
 if(editorStopped)return;
 try{const active=editorActivity;editorActivity=false;await editorHeartbeat(active);}
 catch{
  const remaining=editorRemainingSeconds();
  if(remaining!==null&&remaining<=15&&!editorControlState.protected){
   editorClosed('空闲时间已到，后台服务已关闭。重新运行 helix workflow 即可继续，已保存记录保留。');
  }
 }
}
setInterval(pollEditorControls,10000);setInterval(renderEditorServiceNotice,1000);
window.addEventListener('beforeunload',event=>{if(editorHasDraft()){event.preventDefault();event.returnValue='';}});
setTimeout(async()=>{try{await editorHeartbeat(true);renderEditorControls(await api('editor-status'));}catch{}},500);
