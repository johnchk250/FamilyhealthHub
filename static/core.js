const $=s=>document.querySelector(s), $$=s=>[...document.querySelectorAll(s)];
let FHH_CAPABILITY='';
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

async function api(url,opt={}){const signal=opt.signal;const request={...opt,headers:{...(opt.headers||{}),...(FHH_CAPABILITY?{'X-FHH-Token':FHH_CAPABILITY}:{})}};if(signal)request.signal=signal;if(!request.method||String(request.method).toUpperCase()==='GET')request.cache='no-store';const r=await fetch(url,request);const ct=r.headers.get('content-type')||'';const d=ct.includes('json')?await r.json():await r.text();if(!r.ok)throw new Error(d.error||d||`HTTP ${r.status}`);return d}
function post(url,obj={}){return api(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(obj)})}
function actionAttrs(action,args=[],eventName='click'){const encoded=encodeURIComponent(JSON.stringify(args));return `data-action="${esc(action)}" data-action-args="${esc(encoded)}"${eventName==='click'?'':` data-action-event="${esc(eventName)}"`}`}
function actionArgs(element){try{return JSON.parse(decodeURIComponent(element.dataset.actionArgs||'%5B%5D'))}catch{return[]}}

const ACTION_HANDLERS=Object.freeze({
  closeModal:()=>closeModal(), closeMore:()=>toggleMore(false), removeModal:()=>closeModal(),
  closeBackdrop:(el,args,event)=>{if(event.target===el)closeModal()}, fileInput:()=>$('#backupFileInput')?.click(),
  route:(el,args)=>route(...args), person:(el,args)=>person(...args), openDocument:(el,args)=>openDocument(...args),
  deleteDocument:(el,args)=>deleteDocument(...args), setPreferred:(el,args)=>setPreferred(...args), deleteTextSource:(el,args)=>deleteTextSource(...args),
  quickResolveConflict:(el,args)=>quickResolveConflict(...args), resolveConflict:(el,args)=>resolveConflict(...args),
  acceptProposal:(el,args)=>acceptProposal(...args), editProposal:(el,args)=>editProposal(...args), rejectProposal:(el,args)=>rejectProposal(...args),
  toggleSelectAllVerified:(el,args)=>toggleSelectAllVerified(args[0],el.checked), updateVerifiedSelectionState:(el,args)=>updateVerifiedSelectionState(...args),
  batchDeleteSelectedVerified:(el,args)=>batchDeleteSelectedVerified(...args), clearAcceptedFacts:(el,args)=>clearAcceptedFacts(...args),
  editCanonicalModal:(el,args)=>editCanonicalModal(...args), viewRevisionsModal:(el,args)=>viewRevisionsModal(...args),
  deleteAcceptedFact:(el,args)=>deleteAcceptedFact(...args), addDocumentFactModal:(el,args)=>addDocumentFactModal(...args),
  addCompanion:(el,args)=>addCompanion(...args), resetDocumentExtractions:(el,args)=>resetDocumentExtractions(...args),
  manageDocumentPeople:(el,args)=>manageDocumentPeople(...args),
  openIntakePersonModal:()=>openIntakePersonModal(),
  clearPendingProposals:(el,args)=>clearPendingProposals(...args), pickResult:(el,args)=>pickResult(...args), closeWithResult:(el,args)=>closeWithResult(...args),
  resolveAction:(el,args)=>resolveAction(...args), editTask:(el,args)=>editTask(...args), viewTaskHistory:(el,args)=>viewTaskHistory(...args),
  newTask:(el,args)=>newTask(...args), openMedicationCourseModal:(el,args)=>openMedicationCourseModal(...args),
  deleteCanonicalModal:(el,args)=>deleteCanonicalModal(...args), setMed:(el,args)=>setMed(args[0],el.value,el), setTest:(el,args)=>setTest(args[0],el.value),
  deletePersonModal:(el,args)=>deletePersonModal(...args), deleteRelationshipModal:(el,args)=>deleteRelationshipModal(...args),
  openAIForPerson:(el,args)=>{state.currentAISession=null;state.lastAI=null;aiWorkspace(...args).catch(err)},
  acceptAIChangePlan:(el,args)=>acceptAIChangePlan(...args), rejectAIChangePlan:(el,args)=>rejectAIChangePlan(...args),
  focusAIRevision:()=>focusAIRevision(), copyMessageText:(el,args)=>copyMessageText(el,...args), aiSuggestion:(el,args)=>aiSuggestion(...args),
  copyLastAI:()=>copyLastAI(), downloadDatasetCSV:()=>downloadDatasetCSV(), saveLastAI:(el,args)=>saveLastAI(...args),
  newAIInvestigation:()=>newAIInvestigation(), openAISession:(el,args)=>openAISession(...args), selectAllAI:()=>$$('.ai-person').forEach(c=>c.checked=true),
  toggleAIControls:el=>toggleAIControls(el),
  makeBackup:el=>makeBackup(el), downloadBackup:(el,args)=>downloadBackup(...args), handleBackupUpload:el=>handleBackupUpload(el),
  backupDropZone:(el,args,event)=>{if(event.type==='click')$('#backupFileInput')?.click();else if(event.type==='dragover'){event.preventDefault();el.style.borderColor='var(--accent)'}else if(event.type==='dragleave')el.style.borderColor='';else if(event.type==='drop')handleBackupDrop(event)},
  backupDragOver:(el,args,event)=>{event.preventDefault();el.style.borderColor='var(--accent)'}, backupDragLeave:el=>{el.style.borderColor=''},
  handleBackupDrop:(el,args,event)=>handleBackupDrop(event), onMirrorPathChange:el=>onMirrorPathChange(el), saveMirrorPath:()=>saveMirrorPath(),
  toggleAutoSync:el=>toggleAutoSync(el), syncMirrorAction:(el,args)=>syncMirrorAction(el,...args), inspectMirrorModal:(el,args)=>inspectMirrorModal(...args),
  confirmMirrorRestore:(el,args)=>confirmMirrorRestore(...args), settings:()=>settings(), inspectBackupModal:(el,args)=>inspectBackupModal(...args),
  verifyBackupAction:(el,args)=>verifyBackupAction(args[0],el), confirmRestoreBackup:(el,args)=>confirmRestoreBackup(...args),
  deleteBackupAction:(el,args)=>deleteBackupAction(...args), addProviderModal:()=>addProviderModal(), switchSettingsTab:(el,args)=>switchSettingsTab(...args),
  activateProvider:(el,args)=>activateProvider(...args), testProvider:(el,args)=>testProvider(args[0],el,args[1]), editProviderModal:(el,args)=>editProviderModal(...args),
  deleteProvider:(el,args)=>deleteProvider(...args), stopAI:()=>stopAI(), renameApiKey:(el,args)=>renameApiKey(...args), deleteApiKey:(el,args)=>deleteApiKey(...args),
  fillProviderTemplate:(el,args)=>fillProviderTemplate(...args), loadOpenCodeModels:(el,args)=>loadOpenCodeModels(...args),
  loadOpenRouterModels:(el,args)=>loadOpenRouterModels(...args), executeSafeRestore:(el,args)=>executeSafeRestore(args[0],el),
  executeMirrorRestore:(el,args)=>executeMirrorRestore(args[0],el), closeRefreshSettings:()=>{closeModal();refreshPeople();refreshStatus();settings()},
  closeForceSync:()=>{closeModal();syncMirrorAction(null,true)}, closeConfirmMirror:(el,args)=>{closeModal();confirmMirrorRestore(...args)},
  searchResult:(el,args)=>{args[0]==='document'?openDocument(args[1]):args[0]==='search'?viewSearch(args[1]):route(args[0],args[1]);const input=$('#globalSearch');if(input)input.value='';removeSearch()},
  searchUseSuggestion:(el,args)=>{const q=args[0];const inp=$('#globalSearch');if(inp){inp.value=q;inp.focus()}viewSearch(q);removeSearch()},
  searchSetQuery:(el,args)=>{const q=args[0]||'';state.searchQuery=q;state.searchOffset=0;renderSearchPage();const inp=$('#globalSearch');if(inp)inp.value=q},
  searchOffset:(el,args)=>{const off=Math.max(0,Number(args[0])||0);state.searchOffset=off;renderSearchPage()},
  searchPrev:()=>{state.searchOffset=Math.max(0,(state.searchOffset||0)-(state.searchLimit||20));renderSearchPage()},
  searchNext:()=>{state.searchOffset=(state.searchOffset||0)+(state.searchLimit||20);renderSearchPage()},
  searchFacet:(el,args)=>{const dom=args[0];state.searchDomains=state.searchDomains||new Set();if(state.searchDomains.has(dom))state.searchDomains.delete(dom);else state.searchDomains.add(dom);if(state.currentView==='search')viewSearch(state.searchQuery)},
  searchClearFacets:()=>{state.searchDomains=new Set();if(state.currentView==='search')viewSearch(state.searchQuery)},
  searchNav:(el,args)=>{const q=args[0];viewSearch(q)},
});
function dispatchAction(event){
  const target=event.target;
  if(!target||typeof target.closest!=='function')return;
  let element=target.closest('[data-action]');
  while(element&&(element.hasAttribute('data-action-self')||element.dataset.action==='closeBackdrop')&&target!==element){
    element=element.parentElement?.closest('[data-action]')||null;
  }
  if(!element)return;
  const expected=element.dataset.actionEvent||'click';
  if(expected!=='*'&&event.type!==expected)return;
  const handler=ACTION_HANDLERS[element.dataset.action];
  if(!handler)return;
  if(['click','submit','drop','dragover'].includes(event.type))event.preventDefault();
  Promise.resolve(handler(element,actionArgs(element),event)).catch(err)
}
function bindDelegatedActions(){for(const type of ['click','change','input','keydown','submit','drop','dragover','dragleave'])document.addEventListener(type,dispatchAction)}
function safeMarkdownHref(href){const value=String(href||'').trim();return /^(https?:|mailto:)/i.test(value)||/^(#|\/(?!\/)|\.\.?\/)/.test(value)?value:null}
