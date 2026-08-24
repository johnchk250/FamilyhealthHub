const state={people:[],status:null,currentView:'home',currentPerson:null,currentPersonData:null,lastAI:null,currentAISession:null,aiSessions:[],extractionJobs:{},tasks:[],taskFilter:'current',homeRefreshTimer:null,homeRefreshInFlight:false,homeFingerprint:'',openCodeModels:[],openRouterModels:[],searchQuery:'',searchDomains:new Set(),searchPerson:'',searchDateFrom:'',searchDateTo:'',searchOffset:0,searchLimit:20,searchResults:[],searchFacets:{},searchTotal:0,searchSuggestions:[]};
let searchAbort=null;let searchTimer=null;let searchSelected=-1;
const HOME_REFRESH_MS=15000;
const fmt=d=>d||'—';
const badge=s=>`<span class="badge ${esc(String(s||'unknown').replaceAll(' ','_'))}">${esc(String(s||'unknown').replaceAll('_',' '))}</span>`;
const isOpenAction=a=>['open','needs_confirmation','scheduled','deferred'].includes(a.status);
const isAttentionAction=a=>isOpenAction(a)&&(a.attention_state||'active')==='active';
const lifecycleInfo=domain=>state.status?.lifecycles?.[domain]||null;
const lifecycleStates=(domain,fallback=[])=>lifecycleInfo(domain)?.states||fallback;
const lifecycleTargets=(domain,current)=>{const info=lifecycleInfo(domain);if(!info)return [current].filter(Boolean);const next=info.transitions?.[current];const vals=next?[current,...next]:[current,...info.states];return [...new Set(vals.filter(Boolean))]};
const lifecycleOptions=(domain,current,{all=false}={})=>(all?lifecycleStates(domain,[]):lifecycleTargets(domain,current)).map(v=>`<option value="${esc(v)}" ${String(v)===String(current)?'selected':''}>${esc(String(v).replaceAll('_',' '))}</option>`).join('');
const localISODate=()=>{const d=new Date(),p=n=>String(n).padStart(2,'0');return `${d.getFullYear()}-${p(d.getMonth()+1)}-${p(d.getDate())}`};
const NAV_ICONS={
  home:`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/></svg>`,
  inbox:`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v10"/><path d="m8 9 4 4 4-4"/><path d="M4 13v8h16v-8"/></svg>`,
  documents:`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M7 3h7l5 5v13H7z"/><path d="M14 3v5h5"/></svg>`,
  ai:`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8z"/><path d="M18.5 15l.9 2.1 2.1.9-2.1.9-.9 2.1-.9-2.1-2.1-.9 2.1-.9z"/></svg>`,
  tasks:`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="m8.2 12.3 2.6 2.6 5-5.6"/></svg>`,
  backup:`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l7 3v5.5c0 4.3-2.8 7.4-7 9-4.2-1.6-7-4.7-7-9V6z"/><path d="m9 12 2.2 2.2L15.5 10"/></svg>`,
  person:`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="3.6"/><path d="M4.5 20c.7-3.6 3.9-5.5 7.5-5.5s6.8 1.9 7.5 5.5"/></svg>`,
  people:`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="9.5" cy="8" r="3.5"/><path d="M3.5 20c.7-3.4 3.4-5 6-5s5.3 1.6 6 5"/><path d="M18 7v6M15 10h6"/></svg>`,
  settings:`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/></svg>`,
  more:`<svg viewBox="0 0 24 24" fill="currentColor"><circle cx="5" cy="12" r="1.7"/><circle cx="12" cy="12" r="1.7"/><circle cx="19" cy="12" r="1.7"/></svg>`
};
function toast(msg,ms=2600){const t=$('#toast');t.textContent=msg;t.classList.add('show');clearTimeout(t._timer);t._timer=setTimeout(()=>t.classList.remove('show'),ms)}
function err(e){console.error(e);toast(e.message||String(e),5200)}
function setNav(view,pid){$$('#nav button,#sidebarFooter button').forEach(b=>b.classList.toggle('active',b.dataset.view===view||(view==='person'&&String(b.dataset.pid)===String(pid))))}
function modal(title,html){$('#modalRoot').innerHTML=`<div class="modal-backdrop" data-action="closeBackdrop"><div class="modal"><div class="modal-head"><h2>${esc(title)}</h2><button class="modal-close" aria-label="Close dialog" data-action="closeModal">×</button></div><div class="modal-body">${html}</div></div></div>`}
function closeModal(){$('#modalRoot').innerHTML=''}
async function busy(btn,work,label='Working…'){const old=btn.innerHTML;btn.disabled=true;btn.innerHTML=label;try{return await work()}finally{btn.disabled=false;btn.innerHTML=old}}
function personOptions(selected=''){return state.people.map(p=>`<option value="${p.id}" ${String(selected)===String(p.id)?'selected':''}>${esc(p.name)} — ${esc(p.relation)}</option>`).join('')}
function renderNav(){const box=$('#personNav');box.innerHTML=state.people.map(p=>`<button data-view="person" data-pid="${p.id}"><span class="nav-ico" aria-hidden="true">${NAV_ICONS.person||''}</span>${esc(p.name)}</button>`).join('');bindNav()}
function bindNav(){$$('#nav button,#sidebarFooter button').forEach(b=>{if(b.dataset.view==='more'){b.onclick=()=>toggleMore();return}b.onclick=()=>route(b.dataset.view,b.dataset.pid)});$$('#moreSheet button').forEach(b=>b.onclick=()=>{toggleMore(false);route(b.dataset.view)})}
function toggleMore(force){const s=$('#moreSheet');if(!s)return;if(force!=null)s.hidden=!force;else s.hidden=!s.hidden}
function fillStaticIcons(){$$('#nav [data-ico],#sidebarFooter [data-ico],#moreSheet [data-ico]').forEach(s=>{s.innerHTML=NAV_ICONS[s.dataset.ico]||''})}
async function refreshStatus(){try{state.status=await api('/api/system/status');const chip=$('#aiChip');if(!state.status.ai_enabled){chip.className='chip ai-off';chip.textContent='AI OFF'}else if(state.status.ai_codex){chip.className='chip ai-ready';chip.textContent='AI · CODEX READY'}else if(state.status.ai_cloud){chip.className='chip ai-ready';chip.textContent='AI · CLOUD READY'}else if(state.status.text_server_running||state.status.vision_server_running){chip.className='chip ai-ready';chip.textContent='AI LOCAL · READY'}else{chip.className='chip ai-ready';chip.textContent='AI LOCAL · ON DEMAND'}}catch(e){console.error(e)}}
async function refreshPeople(){state.people=await api('/api/persons');renderNav()}
async function init(){bindDelegatedActions();await Promise.all([refreshPeople(),refreshStatus()]);bindNav();fillStaticIcons();setupSearch();document.addEventListener('keydown',e=>{if(e.key==='Escape')toggleMore(false)});document.addEventListener('visibilitychange',()=>{if(state.currentView!=='home')return;if(document.visibilityState==='visible'){startHomeAutoRefresh();refreshHome(true)}else stopHomeAutoRefresh()});window.addEventListener('focus',()=>{if(state.currentView==='home')refreshHome(true)});route('home')}
function stopHomeAutoRefresh(){if(state.homeRefreshTimer){clearInterval(state.homeRefreshTimer);state.homeRefreshTimer=null}}
function startHomeAutoRefresh(){stopHomeAutoRefresh();if(state.currentView==='home'&&document.visibilityState==='visible')state.homeRefreshTimer=setInterval(()=>refreshHome(true),HOME_REFRESH_MS)}
function updateHomeRefreshLabel(){const label=$('#homeRefreshStatus');if(label)label.textContent=`Live · Updated ${new Date().toLocaleTimeString([], {hour:'numeric',minute:'2-digit'})}`}
async function fetchDashboard(){return api(`/api/dashboard?_=${Date.now()}`)}
async function refreshHome(quiet=false){if(state.currentView!=='home'||state.homeRefreshInFlight)return;state.homeRefreshInFlight=true;try{const d=await fetchDashboard();const fingerprint=JSON.stringify(d);if(!quiet||fingerprint!==state.homeFingerprint){renderHome(d);state.homeFingerprint=fingerprint}else updateHomeRefreshLabel()}catch(e){console.error('Homepage refresh failed:',e)}finally{state.homeRefreshInFlight=false}}
async function route(view,pid){if(view==='home')startHomeAutoRefresh();else stopHomeAutoRefresh();state.currentView=view;state.currentPerson=pid?Number(pid):null;document.body.classList.toggle('ai-active',view==='ai');setNav(view,pid);window.scrollTo(0,0);if(view!=='ai')$('#main').className='';try{if(view==='home')return await home();if(view==='inbox')return await inbox();if(view==='documents')return await documents();if(view==='ai')return await aiWorkspace(state.currentPerson||null);if(view==='tasks')return await tasks();if(view==='backup')return await settings('backup');if(view==='people')return await peoplePage();if(view==='settings')return await settings('ai');if(view==='search')return await viewSearch(pid||state.searchQuery);if(view==='person')return await person(Number(pid));}catch(e){console.error('Route error:',e);$('#main').innerHTML=`<div class="notice danger"><b>Could not open this page.</b><div>${esc(e.message||e)}</div></div>`}}
function highlightText(text,tokens){if(!text||!tokens||!tokens.length)return esc(text||'');let out=esc(text);for(const tok of tokens){if(!tok||tok.length<2)continue;const re=new RegExp('('+tok.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')+')','gi');out=out.replace(re,'<mark>$1</mark>')}return out}
function setupSearch(){
  const inp=$('#globalSearch');if(!inp)return;
  // Enhance placeholder to hint new capabilities
  inp.placeholder='Search people, medicines, tests, reports, notes…  (try "bp" → blood pressure)';
  inp.setAttribute('role','combobox');inp.setAttribute('aria-expanded','false');inp.setAttribute('aria-autocomplete','list');
  const wrap=inp.closest('.search-wrap');if(wrap){wrap.setAttribute('role','search')}
  inp.oninput=()=>{
    clearTimeout(searchTimer);
    const q=inp.value.trim();
    state.searchQuery=q;
    searchSelected=-1;
    if(q.length<2){removeSearch();if(searchAbort){try{searchAbort.abort()}catch{};searchAbort=null}return}
    searchTimer=setTimeout(()=>globalSearch(q),260);
  };
  inp.onkeydown=e=>{
    const pop=document.querySelector('.search-results');
    const items=pop?$$('.search-results .search-result'): [];
    if(e.key==='Escape'){inp.value='';state.searchQuery='';removeSearch();inp.setAttribute('aria-expanded','false');return}
    if(e.key==='Enter'){
      if(searchSelected>=0&&items[searchSelected]){e.preventDefault();items[searchSelected].click();return}
      // Go to full search page
      e.preventDefault();removeSearch();viewSearch(inp.value.trim());return
    }
    if(e.key==='ArrowDown'){
      e.preventDefault();
      if(!items.length)return;
      searchSelected=Math.min(searchSelected+1,items.length-1);
      items.forEach((el,i)=>el.classList.toggle('active',i===searchSelected));
      items[searchSelected]?.scrollIntoView({block:'nearest'});
    }else if(e.key==='ArrowUp'){
      e.preventDefault();
      if(!items.length)return;
      searchSelected=Math.max(searchSelected-1,0);
      items.forEach((el,i)=>el.classList.toggle('active',i===searchSelected));
      items[searchSelected]?.scrollIntoView({block:'nearest'});
    }
    if(e.key==='ArrowDown'||e.key==='ArrowUp'){if(pop)inp.setAttribute('aria-expanded','true')}
  };
  // Click outside to dismiss
  document.addEventListener('click',e=>{if(!e.target.closest('.search-wrap')&&!e.target.closest('.search-results')){removeSearch();inp.setAttribute('aria-expanded','false')}});
  // Focus to reopen if query present
  inp.addEventListener('focus',()=>{if(inp.value.trim().length>=2&&!document.querySelector('.search-results'))globalSearch(inp.value.trim())});
}
function removeSearch(){const el=document.querySelector('.search-results');if(el)el.remove();const inp=$('#globalSearch');if(inp)inp.setAttribute('aria-expanded','false');if(searchAbort){try{searchAbort.abort()}catch{};searchAbort=null}searchSelected=-1}
async function globalSearch(q){
  if(!q||q.trim().length<2){removeSearch();return}
  // Abort previous request
  if(searchAbort){try{searchAbort.abort()}catch{}}
  searchAbort=new AbortController();
  const tokens=q.trim().toLowerCase().split(/\s+/).filter(Boolean).slice(0,12);
  try{
    const params=new URLSearchParams({q:q.trim(),limit:'18'});
    // If filter domains active and we're on search page, respect? For popover, search all
    const d=await api('/api/search?'+params.toString(),{signal:searchAbort.signal});
    // Race check: if query changed, discard stale result
    const current=$('#globalSearch')?.value.trim()||q;
    if(current!==q.trim())return;
    removeSearch();
    const results=d.results||[];
    const facets=d.facets||{};
    const suggestions=d.suggestions||[];
    const total=d.total||results.length;
    const div=document.createElement('div');
    div.className='search-results';
    div.setAttribute('role','listbox');div.setAttribute('aria-label','Search results');
    // Group by type
    const typeOrder=['person','document','document_text','condition','medication','test','visit','timeline','action','artifact','ai_session'];
    const grouped={};
    for(const r of results){(grouped[r.type]=grouped[r.type]||[]).push(r)}
    const typeMeta={
      person:{label:'People',icon:'○',view:'person'},
      document:{label:'Documents',icon:'▭',view:'document'},
      document_text:{label:'In-document text',icon:'¶',view:'document'},
      condition:{label:'Conditions',icon:'⚕',view:'person'},
      medication:{label:'Medications',icon:'💊',view:'person'},
      test:{label:'Tests',icon:'🧪',view:'person'},
      visit:{label:'Visits',icon:'🏥',view:'person'},
      timeline:{label:'Timeline',icon:'•',view:'person'},
      action:{label:'Tasks',icon:'✓',view:'person'},
      artifact:{label:'Artifacts',icon:'✎',view:'ai'},
      ai_session:{label:'AI sessions',icon:'✦',view:'ai'}
    };
    let html='';
    if(!results.length){
      html+=`<div class="search-empty"><div class="empty" style="border:0;padding:18px 16px"><b>No matches</b><div class="small muted">Try fewer words, check spelling, or use synonyms like bp → blood pressure.</div>`;
      if(suggestions.length)html+=`<div class="search-suggestions">${suggestions.map(s=>`<button class="ghost smallbtn" ${actionAttrs('searchUseSuggestion',[s])}>Did you mean <b>${esc(s)}</b>?</button>`).join('')}</div>`;
      html+=`</div></div>`;
      // Quick link to full page
      html+=`<div class="search-footer"><button class="ghost smallbtn" ${actionAttrs('searchNav',[q.trim()])}>Open full search</button></div>`;
    }else{
      // Render grouped sections (max 3 per group in popover, then "view all")
      html+=`<div class="search-pop-header"><span class="small muted">${total} result${total===1?'':'s'}</span><span class="small muted">${Object.keys(facets).length} types</span></div>`;
      for(const kind of typeOrder){
        const items=grouped[kind];if(!items||!items.length)continue;
        const meta=typeMeta[kind]||{label:kind,icon:'•'};
        html+=`<div class="search-group"><div class="search-group-head"><span class="search-group-icon">${meta.icon}</span><b>${meta.label}</b><span class="badge">${items.length}</span></div>`;
        for(const r of items.slice(0,3)){
          const view = r.route?.view||meta.view;
          const id = r.route?.id||r.id;
          // For popover, document_text routes to document, others to person/ai as per route
          let routeView=view, routeId=id;
          if(r.type==='document_text'){routeView='document';routeId=r.id}
          // highlight with backend expanded tokens for synonym support
          const hlTokens=r.matched_tokens&&r.matched_tokens.length?r.matched_tokens:tokens;
          const titleH=highlightText(r.title||r.name||'Untitled', hlTokens);
          const snippetH=r.snippet? highlightText(r.snippet, hlTokens):'';
          const metaLine=[esc(r.person_name||''), r.date?fmt(r.date):'', r.subtype?esc(r.subtype):''].filter(Boolean).join(' · ');
          html+=`<div class="search-result" role="option" tabindex="-1" ${actionAttrs('searchResult',[routeView,routeId])}><div class="search-result-top"><span class="search-type">${esc(meta.label.slice(0,12))}</span>${r.relevance<=2?'<span class="search-exact-badge">exact</span>':''}</div><div class="search-title">${titleH}</div>${metaLine?`<div class="small muted search-meta">${esc(metaLine)}</div>`:''}${snippetH?`<div class="small search-snippet">${snippetH}</div>`:''}</div>`;
        }
        if(items.length>3)html+=`<div class="search-group-more"><button class="ghost smallbtn" ${actionAttrs('searchNav',[q.trim()])}>View ${items.length-3} more in ${meta.label} →</button></div>`;
        html+=`</div>`;
      }
      if(suggestions.length)html+=`<div class="search-suggestions pop-suggestions"><span class="small muted">Did you mean:</span> ${suggestions.map(s=>`<button class="ghost smallbtn" ${actionAttrs('searchUseSuggestion',[s])}>${esc(s)}</button>`).join('')}</div>`;
      html+=`<div class="search-footer"><button class="primary smallbtn" ${actionAttrs('searchNav',[q.trim()])}>View all ${total} results →</button><span class="small muted">↵ full search</span></div>`;
    }
    div.innerHTML=html;
    $('.topbar').appendChild(div);
    $('#globalSearch')?.setAttribute('aria-expanded','true');
    searchSelected=-1;
  }catch(e){
    if(e.name==='AbortError')return;
    console.error(e);
    // Don't remove existing popover on error to avoid flicker
  }
}
async function viewSearch(q){
  const query=(q!=null?String(q):'').trim() || state.searchQuery || ($('#globalSearch')?.value||'').trim();
  state.searchQuery=query;
  // Ensure search view state
  state.currentView='search';
  setNav('search');
  document.body.classList.remove('ai-active');
  $('#main').className='';
  window.scrollTo(0,0);
  await renderSearchPage();
}
async function renderSearchPage(){
  const q=state.searchQuery||'';
  const inpVal=$('#globalSearch')?.value||'';
  if(inpVal!==q && $('#globalSearch'))$('#globalSearch').value=q;
  const offset=state.searchOffset||0;
  const limit=state.searchLimit||20;
  const domains=state.searchDomains&&state.searchDomains.size?[...state.searchDomains].join(','):'';
  const person_id=state.searchPerson||'';
  const date_from=state.searchDateFrom||'';
  const date_to=state.searchDateTo||'';
  $('#main').innerHTML=`<div class="page-head"><div><div class="eyebrow">Search vault</div><h1>Search</h1><p>Typed search across people, documents, conditions, medications, tests, visits, timeline, tasks and AI sessions. Uses tokenized matching, synonym expansion (bp→blood pressure) and relevance ranking.</p></div></div>
  <div class="card search-page-controls">
    <div class="form-grid search-controls-grid">
      <label><span class="field-label">Query</span><div style="display:flex;gap:8px"><input id="searchPageInput" value="${esc(q)}" placeholder="e.g. blood pressure, metformin, LDL, hyperlipidemia" style="flex:1"><button class="primary" id="searchPageGo">Search</button></div></label>
      <label><span class="field-label">Person</span><select id="searchPersonSel"><option value="">Everyone</option>${state.people.map(p=>`<option value="${p.id}" ${String(state.searchPerson)===String(p.id)?'selected':''}>${esc(p.name)}</option>`).join('')}<option value="__none__" ${state.searchPerson==='__none__'?'selected':''}>Unassigned</option></select></label>
    </div>
    <div class="form-grid" style="margin-top:10px">
      <label><span class="field-label">From date</span><input type="date" id="searchFrom" value="${esc(date_from)}"></label>
      <label><span class="field-label">To date</span><input type="date" id="searchTo" value="${esc(date_to)}"></label>
    </div>
    <div class="search-facet-row" style="margin-top:14px">
      <span class="small muted" style="font-weight:700">Filter types:</span>
      <div class="search-facets">
        ${['person','document','document_text','condition','medication','test','visit','timeline','action','artifact','ai_session'].map(k=>{
          const label={person:'People',document:'Docs',document_text:'Text',condition:'Conditions',medication:'Meds',test:'Tests',visit:'Visits',timeline:'Timeline',action:'Tasks',artifact:'Artifacts',ai_session:'AI'}[k]||k;
          const active=state.searchDomains.has(k)?'active':'';return `<button class="filter-chip ${active}" data-domain="${k}">${label}</button>`;
        }).join('')}
        <button class="ghost smallbtn" id="searchClearDomains">Clear</button>
      </div>
    </div>
  </div>
  <div id="searchPageResults"><div class="empty">Enter a query to search.</div></div>`;
  // Bind controls
  const go=()=>{const v=$('#searchPageInput')?.value.trim()||'';state.searchQuery=v;state.searchOffset=0;state.searchPerson=$('#searchPersonSel')?.value||'';state.searchDateFrom=$('#searchFrom')?.value||'';state.searchDateTo=$('#searchTo')?.value||'';renderSearchPage()};
  $('#searchPageGo').onclick=go;
  $('#searchPageInput').onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();go()}};
  $('#searchPersonSel').onchange=e=>{state.searchPerson=e.target.value;state.searchOffset=0;renderSearchPage()};
  $('#searchFrom').onchange=e=>{state.searchDateFrom=e.target.value;state.searchOffset=0;renderSearchPage()};
  $('#searchTo').onchange=e=>{state.searchDateTo=e.target.value;state.searchOffset=0;renderSearchPage()};
  $$('.search-facets .filter-chip').forEach(b=>b.onclick=()=>{const d=b.dataset.domain;if(state.searchDomains.has(d))state.searchDomains.delete(d);else state.searchDomains.add(d);b.classList.toggle('active');state.searchOffset=0;renderSearchPage()});
  $('#searchClearDomains').onclick=()=>{state.searchDomains.clear();$$('.search-facets .filter-chip').forEach(b=>b.classList.remove('active'));state.searchOffset=0;renderSearchPage()};
  if(!q||q.length<2){
    $('#searchPageResults').innerHTML=`<div class="card empty">Type at least 2 characters to search. Try <b>htn</b>, <b>bp</b>, <b>ldl</b> or <b>metformin</b>.</div>`;
    return;
  }
  $('#searchPageResults').innerHTML=`<div class="card empty">Searching <b>${esc(q)}</b>…</div>`;
  try{
    const params=new URLSearchParams({q,limit:String(limit),offset:String(offset)});
    if(state.searchPerson)params.set('person_id',state.searchPerson==='__none__'?'0':state.searchPerson);
    if(state.searchDateFrom)params.set('date_from',state.searchDateFrom);
    if(state.searchDateTo)params.set('date_to',state.searchDateTo);
    if(state.searchDomains.size)params.set('domains',[...state.searchDomains].join(','));
    const d=await api('/api/search?'+params.toString());
    state.searchResults=d.results||[];
    state.searchFacets=d.facets||{};
    state.searchTotal=d.total||0;
    state.searchSuggestions=d.suggestions||[];
    const tokens=q.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const typeLabel={person:'People',document:'Documents',document_text:'Document text',condition:'Conditions',medication:'Medications',test:'Tests',visit:'Visits',timeline:'Timeline',action:'Tasks',artifact:'Artifacts',ai_session:'AI sessions'};
    const groupOrder=['person','document','document_text','condition','medication','test','visit','timeline','action','artifact','ai_session'];
    const grouped={};for(const r of state.searchResults)(grouped[r.type]=grouped[r.type]||[]).push(r);
    let html=`<div class="search-page-meta"><span class="badge">${state.searchTotal} total</span> ${Object.entries(state.searchFacets).map(([k,v])=>`<span class="badge ${state.searchDomains.has(k)?'active':''}">${typeLabel[k]||k}: ${v}</span>`).join(' ')} ${d.query?`<span class="small muted">for “${esc(d.query)}”</span>`:''}</div>`;
    if(state.searchSuggestions.length)html+=`<div class="notice">Did you mean: ${state.searchSuggestions.map(s=>`<button class="ghost smallbtn" ${actionAttrs('searchSetQuery',[s])}>${esc(s)}</button>`).join(' ')}</div>`;
    if(!state.searchResults.length){
      html+=`<div class="card empty"><b>No matches for “${esc(q)}”</b><div class="small muted">Try fewer keywords, check spelling, or use synonyms like bp → blood pressure, htn → hypertension, dm → diabetes.</div></div>`;
    }else{
      for(const kind of groupOrder){
        const items=grouped[kind];if(!items||!items.length)continue;
        html+=`<div class="section"><div class="section-head"><h2>${typeLabel[kind]||kind} <span class="badge">${items.length}${state.searchFacets[kind]&&state.searchFacets[kind]>items.length?` / ${state.searchFacets[kind]}`:''}</span></h2></div><div class="record-stack">`;
        for(const r of items){
          const route = r.route||{view:'person',id:r.person_id};
          let view=route.view, id=route.id;
          if(r.type==='document_text'){view='document';id=r.id}
          const hl=r.matched_tokens&&r.matched_tokens.length?r.matched_tokens:tokens;
          const titleH=highlightText(r.title||'Untitled', hl);
          const snippetH=r.snippet? highlightText(r.snippet, hl):'';
          const meta=[r.person_name?esc(r.person_name):'', r.date?fmt(r.date):'', r.subtype?esc(r.subtype):'', r.relevance!=null?`relevance ${r.relevance}`:''].filter(Boolean).join(' · ');
          html+=`<div class="record-card search-result-card" style="cursor:pointer" ${actionAttrs('searchResult',[view,id])}><div class="record-card-head"><div class="record-card-heading"><div class="record-kicker">${esc(typeLabel[kind]||kind)}</div><h3>${titleH}</h3><div class="small muted">${esc(meta)}</div>${snippetH?`<div class="record-long-text small" style="margin-top:6px">${snippetH}</div>`:''}</div><div class="record-badges"><span class="badge">${esc(r.type)}</span>${r.relevance<=2?'<span class="badge ok">exact</span>':''}</div></div></div>`;
        }
        html+=`</div></div>`;
      }
      // Pagination
      const pages=Math.ceil(state.searchTotal/limit);
      const cur=Math.floor(offset/limit)+1;
      if(pages>1){
        html+=`<div class="card" style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap"><span class="small muted">Page ${cur} of ${pages} · ${state.searchTotal} results</span><div style="display:flex;gap:8px">`;
        if(offset>0)html+=`<button class="secondary smallbtn" ${actionAttrs('searchPrev',[])}>← Prev</button>`;
        if(offset+limit<state.searchTotal)html+=`<button class="secondary smallbtn" ${actionAttrs('searchNext',[])}>Next →</button>`;
        html+=`</div></div>`;
      }
    }
    $('#searchPageResults').innerHTML=html;
  }catch(e){
    $('#searchPageResults').innerHTML=`<div class="notice danger">Search failed: ${esc(e.message||e)}</div>`;
  }
}
const TASK_TYPE_HINTS={
  test:'Record the result when it comes back — see the Tests tab.',
  appointment:'Log the visit after it happens (Visits tab).',
  followup:'Confirm status at the next contact and update the record.',
  medication:'Update the medication record once details are known.',
  document:'Attach or import the supporting document.',
  task:'Mark done when the next step is complete.',
  other:'Record the outcome when resolved.'
};
function timeAgo(iso){if(!iso)return '';const t=new Date(iso).getTime(),m=Math.max(0,Math.floor((Date.now()-t)/60000));if(m<1)return 'just now';if(m<60)return m+' min ago';const h=Math.floor(m/60);if(h<24)return h+' hr ago';const days=Math.floor(h/24);if(days<7)return days+' day'+(days>1?'s':'')+' ago';if(days<30)return Math.floor(days/7)+' wk ago';if(days<365)return Math.floor(days/30)+' mo ago';return Math.floor(days/365)+' yr ago'}
function dueInfo(a){if(!isOpenAction(a)||!a.due_date)return{cls:'',label:''};const today=new Date();today.setHours(0,0,0,0);const due=new Date(a.due_date+'T00:00:00');const diff=Math.round((due-today)/86400000);if(diff<0)return{cls:'overdue',label:`Overdue ${Math.abs(diff)}d`};if(diff===0)return{cls:'due-today',label:'Due today'};if(diff<=3)return{cls:'due-soon',label:`Due in ${diff}d`};return{cls:'',label:`Due ${fmt(a.due_date)}`}}
function hasResult(a){return !!(a.linked_test_id&&a.linked_test_status==='completed')}
function taskSourceHTML(a){if(!a.source_document_id)return'';return `<div class="task-source"><button class="ghost smallbtn task-source-btn" ${actionAttrs('openDocument',[a.source_document_id], 'click')} title="Open source document">${a.document_title?'From document: '+esc(a.document_title):'From document'}</button></div>`}
function actionHTML(a){const terminal=!isOpenAction(a),symbol=a.status==='done'?'✓':a.status==='cancelled'?'–':a.status==='declined'?'×':a.status==='superseded'?'↪':'•',resolved=a.resolved_at||a.completed_at,due=dueInfo(a),result=hasResult(a),why=a.reason||a.notes;return `<div class="task-row ${due.cls||''}"><div class="task-state ${terminal?'terminal':''}" title="${esc(a.status)}">${symbol}</div><div class="task-main"><div class="task-title-line"><b>${esc(a.title)}</b> ${badge(a.status)} ${badge(a.priority)}${a.action_type&&a.action_type!=='task'?` ${badge(a.action_type)}`:''}${isOpenAction(a)&&!isAttentionAction(a)?' <span class="badge">background</span>':''}</div><div class="small muted task-meta">${esc(a.person_name||'Family')}${a.responsible_person?` · responsible: ${esc(a.responsible_person)}`:''}${a.order_date?` · recommended ${fmt(a.order_date)}`:''}${a.created_at?` · added ${timeAgo(a.created_at)}`:''}${isOpenAction(a)?(a.due_date?` · due ${fmt(a.due_date)}`:''):` · resolved ${fmt(resolved?.slice?.(0,10)||resolved)}`}</div>${due.label?`<div class="small ${due.cls?'due-'+due.cls:''}">${esc(due.label)}</div>`:''}${why?`<div class="small task-why"><b>Why:</b> ${esc(why)}</div>`:''}${a.reason&&a.notes?`<div class="small muted task-note">${esc(a.notes)}</div>`:''}${taskSourceHTML(a)}${a.action_type&&TASK_TYPE_HINTS[a.action_type]&&!terminal?`<div class="small muted task-hint">${esc(TASK_TYPE_HINTS[a.action_type])}</div>`:''}${result?`<div class="notice ok task-result-banner">✓ Result recorded: <b>${esc(a.linked_test_name)}</b>${a.linked_test_result?` — ${esc(a.linked_test_result)}${a.linked_test_unit?` ${esc(a.linked_test_unit)}`:''}`:''}${a.linked_test_date?` on ${fmt(a.linked_test_date)}`:''}. ${a.intent_kind==='followup'?'The result is available, but this follow-up remains separate until the consultation/update is documented.':'This test is complete in the Tests tab.'}</div>`:''}${a.outcome_reason?`<div class="small outcome-note"><b>Outcome:</b> ${esc(a.outcome_reason)}</div>`:''}${a.completion_evidence?`<div class="small evidence-note"><b>Evidence:</b> ${esc(a.completion_evidence)}</div>`:''}${a.superseded_by_action_id?`<div class="small muted task-note">↪ Replaced by another task</div>`:''}</div><div class="task-controls">${!terminal?`<button class="ghost smallbtn" ${actionAttrs('pickResult',[a.id], 'click')} title="Choose which test result this task refers to">${result?'Change result':'Link result'}</button>`:''}${result&&!terminal?`<button class="secondary smallbtn result-close-btn" ${actionAttrs('closeWithResult',[a.id], 'click')}>✓ Close with result</button>`:''}<button class="secondary smallbtn" ${actionAttrs('resolveAction',[a.id], 'click')}>${terminal?'Review outcome':'Update outcome'}</button><button class="ghost smallbtn" ${actionAttrs('editTask',[a.id], 'click')}>Edit</button><button class="ghost smallbtn" ${actionAttrs('viewTaskHistory',[a.id], 'click')}>History</button></div></div>`}
async function viewTaskHistory(id){try{const ctx=await actionContext(id),a=ctx.action;modal('Task history',`<div class="notice"><b>${esc(a.title)}</b><div class="small muted">${esc(a.status.replaceAll('_',' '))}${a.created_at?` · created ${esc((a.created_at||'').replace('T',' ').slice(0,16))}`:''}</div></div><div class="action-history">${actionHistoryHTML(ctx.history)}</div>`) }catch(e){err(e)}}
async function pickResult(id){let a=(state.tasks||[]).find(x=>x.id===id);if(!a){try{const ctx=await actionContext(id);a=ctx.action}catch(e){return err(e)}}const d=await api(`/api/action/${id}/tests`),tests=d.tests||[],opts=tests.length?tests.map(t=>{const checked=a.linked_test_id===t.id?'checked':'';const val=(t.result_value!==null&&t.result_value!==undefined&&t.result_value!=='')?` — ${esc(t.result_value)}${t.unit?` ${esc(t.unit)}`:''}`:'';return `<label class="pick-opt ${checked?'picked':''}"><input type="radio" name="test_id" value="${t.id}" ${checked}> <b>${esc(t.name)}</b><div class="small muted">${t.test_date?fmt(t.test_date):'no date'}${val}</div></label>`}).join(''):'<div class="empty">No completed results on record for this person yet.</div>';modal('Link a result to this task',`<div class="notice"><b>${esc(a.title)}</b><div class="small muted">Choose which completed test report this task refers to.${a.linked_test_id?` Currently linked to <b>${esc(a.linked_test_name||('#'+a.linked_test_id))}</b>.`:' Not linked to any result yet.'} This only records the relationship — it does not create or alter any test record.</div></div><form id="pickResultForm">${opts}<div style="margin-top:14px;display:flex;gap:8px;flex-wrap:wrap"><button class="primary" type="submit">Link result</button>${a.linked_test_id?`<button class="ghost" type="button" id="unlinkResultBtn">Unlink</button>`:''}<button class="ghost" type="button" data-action="closeModal">Cancel</button></div></form>`);const f=$('#pickResultForm');f.querySelectorAll('input[type=radio]').forEach(r=>r.onchange=()=>f.querySelectorAll('.pick-opt').forEach(l=>l.classList.toggle('picked',l.querySelector('input')===r&&r.checked)));const unlink=$('#unlinkResultBtn');if(unlink)unlink.onclick=async()=>{try{await post(`/api/action/${id}/link`,{test_id:null});closeModal();toast('Result link removed');route('tasks')}catch(e){err(e)}};f.onsubmit=async e=>{e.preventDefault();const r=f.querySelector('input[type=radio]:checked');if(!r)return toast('Select a result to link');const btn=f.querySelector('button.primary');try{await busy(btn,()=>post(`/api/action/${id}/link`,{test_id:Number(r.value)}),'Linking…');closeModal();toast('Result linked');route('tasks')}catch(x){err(x)}}}
async function closeWithResult(id){let a=(state.tasks||[]).find(x=>x.id===id);if(!a){try{const ctx=await actionContext(id);a=ctx.action}catch(e){return err(e)}}const result=a.linked_test_result?`${a.linked_test_result}${a.linked_test_unit?` ${a.linked_test_unit}`:''}`:null;const evidence=a.linked_test_name?`Result recorded for ${a.linked_test_name}${a.linked_test_date?` on ${a.linked_test_date}`:''}${result?` (${result})`:''}`:'Test result recorded';let opts='';try{const d=await api(`/api/action/${id}/tests`);const tests=d.tests||[];opts=tests.length?`<label><span class="field-label">Which result closes this task?</span><select name="test_id"><option value="">Keep current link (${esc(a.linked_test_name||'none')})</option>${tests.map(t=>`<option value="${t.id}" ${a.linked_test_id===t.id?'selected':''}>${esc(t.name)} — ${t.test_date?fmt(t.test_date):'no date'}${(t.result_value!==null&&t.result_value!==undefined&&t.result_value!=='')?` (${esc(t.result_value)}${t.unit?` ${esc(t.unit)}`:''})`:''}</option>`).join('')}</select></label>`:''}catch(e){}modal('Close task with result',`<div class="notice ok"><b>${esc(a.title)}</b><div class="small">The result is already recorded in the Tests tab. Closing this task records the outcome with that result as evidence — it does not create or alter any medical record.</div></div><form id="resultCloseForm">${opts}<label><span class="field-label">Evidence note</span><textarea name="completion_evidence">${esc(evidence)}</textarea></label><button class="primary">✓ Close as done</button></form>`);const f=$('#resultCloseForm');f.onsubmit=async e=>{e.preventDefault();const btn=f.querySelector('button.primary'),sel=f.querySelector('[name=test_id]'),payload={outcome:'done',completion_evidence:f.querySelector('[name=completion_evidence]').value.trim()||evidence};if(sel&&sel.value)payload.linked_test_id=Number(sel.value);try{await busy(btn,()=>post(`/api/action/${id}/resolve`,payload),'Closing…');closeModal();toast('Task closed with result');route('tasks')}catch(x){err(x)}}}
async function actionContext(id){return api(`/api/action/${id}/history`)}
function actionHistoryHTML(items){return items.length?items.slice(0,8).map(x=>`<div class="action-history-row"><div>${badge(x.to_status||x.event_type)} <b>${esc((x.event_type||'updated').replaceAll('_',' '))}</b></div><div class="small muted">${esc((x.occurred_at||'').replace('T',' '))}</div>${x.reason?`<div class="small">${esc(x.reason)}</div>`:''}${x.evidence?`<div class="small"><b>Evidence:</b> ${esc(x.evidence)}</div>`:''}</div>`).join(''):'<div class="small muted">No outcome changes recorded yet.</div>'}
async function resolveAction(id){try{const ctx=await actionContext(id),a=ctx.action,all=await api('/api/actions'),terminal=!isOpenAction(a),replacementOptions=all.filter(x=>x.id!==id&&isOpenAction(x)).map(x=>`<option value="${x.id}">${esc(x.person_name||'Family')} — ${esc(x.title)}</option>`).join('');modal('Update task outcome',`<div class="notice"><b>${esc(a.title)}</b><div class="small">Current state: ${esc(a.status.replaceAll('_',' '))}. Record what happened; this does not create or alter a medical test result.</div></div><form id="actionOutcomeForm"><label><span class="field-label">Outcome</span><select name="outcome" id="actionOutcome"><option value="">Choose…</option><option value="done">Completed</option><option value="cancelled">Cancelled / no longer needed</option><option value="declined">Decided not to proceed</option><option value="deferred">Deferred / rescheduled</option><option value="superseded">Replaced by another task</option>${terminal?'<option value="reopen">Reopen as active</option>':''}</select></label><label id="actionOutcomeDateWrap"><span class="field-label">Outcome date</span><input name="outcome_date" type="date" value="${localISODate()}"></label><label id="actionOutcomeReasonWrap"><span class="field-label" id="actionOutcomeReasonLabel">Reason / outcome note</span><textarea name="reason" placeholder="Why was this cancelled, declined, deferred, or replaced?"></textarea></label><label id="actionOutcomeEvidenceWrap"><span class="field-label">Completion evidence (optional)</span><textarea name="completion_evidence" placeholder="Example: performed on 2026-08-14; result stored as TEST-42; confirmed at clinic"></textarea><div class="hint">Completion means the action happened. Enter medical findings separately as a test/document record.</div></label><label id="actionOutcomeDueWrap"><span class="field-label">New due date</span><input name="due_date" type="date" value="${esc(a.due_date||'')}"></label><label id="actionOutcomeReplacementWrap"><span class="field-label">Replacement task (optional)</span><select name="superseded_by_action_id"><option value="">No linked replacement</option>${replacementOptions}</select></label><button class="primary">Save outcome</button></form><details class="action-history"><summary><b>Task history (${ctx.history.length})</b></summary>${actionHistoryHTML(ctx.history)}</details>`);const form=$('#actionOutcomeForm'),outcome=$('#actionOutcome'),dateWrap=$('#actionOutcomeDateWrap'),reasonWrap=$('#actionOutcomeReasonWrap'),reasonLabel=$('#actionOutcomeReasonLabel'),evidenceWrap=$('#actionOutcomeEvidenceWrap'),dueWrap=$('#actionOutcomeDueWrap'),replacementWrap=$('#actionOutcomeReplacementWrap'),reason=form.querySelector('[name=reason]'),due=form.querySelector('[name=due_date]');const sync=()=>{const v=outcome.value;dateWrap.hidden=['','deferred','reopen'].includes(v);reasonWrap.hidden=['','done','reopen'].includes(v);evidenceWrap.hidden=v!=='done';dueWrap.hidden=!['deferred','reopen'].includes(v);replacementWrap.hidden=v!=='superseded';reason.required=false;due.required=v==='deferred';reasonLabel.textContent=v==='deferred'?'Reason for deferral (optional)':v==='superseded'?'Why this was replaced (optional)':'Reason / outcome note (optional)'};outcome.onchange=sync;sync();form.onsubmit=async e=>{e.preventDefault();try{if(!outcome.value)throw new Error('Choose an outcome');await post(`/api/action/${id}/resolve`,Object.fromEntries(new FormData(form).entries()));closeModal();toast('Task outcome recorded');route(state.currentView,state.currentPerson)}catch(x){err(x)}}}catch(e){err(e)}}
async function editTask(id){try{const {action:a}=await actionContext(id);modal('Edit task',taskFormHTML(a));bindTaskForm($('#taskEditForm'),async payload=>{await post(`/api/action/${id}/edit`,payload);closeModal();toast('Task details updated');route(state.currentView,state.currentPerson)})}catch(e){err(e)}}
function docRow(d){const icon=d.doc_type?.includes('Prescription')?'Rx':d.doc_type?.includes('Report')?'LAB':'DOC';return `<div class="doc-row"><div class="doc-icon">${icon}</div><div><div class="doc-title" ${actionAttrs('openDocument',[d.id], 'click')}>${esc(d.title)}</div><div class="doc-meta">${esc(d.primary_person||d.person_name||'')} · ${fmt(d.date)} · ${esc(d.doc_type)} · ${badge(d.processing_status||'stored')}</div>${d.proposal_count?`<div class="small doc-review-count">${d.proposal_count} item${d.proposal_count===1?'':'s'} waiting for review</div>`:''}</div><div class="doc-actions"><button class="secondary smallbtn" ${actionAttrs('openDocument',[d.id], 'click')}>Open</button><button class="ghost smallbtn danger-text" ${actionAttrs('deleteDocument',[d.id], 'click')} title="Delete this document and its extracted facts" aria-label="Delete document">🗑</button></div></div>`}
function renderHome(d){state.people=d.people||[];renderNav();$('#inboxCount').textContent=d.stats.review_ready||'';$('#main').innerHTML=`<div class="page-head"><div><div class="eyebrow">Private family workspace</div><h1>Your health records, organized around evidence.</h1><p>Original documents stay authoritative. Local AI can transcribe, organize, compare and prepare review-ready material without becoming the medical source of truth.</p><div class="small muted" id="homeRefreshStatus" role="status">Live · Updated ${new Date().toLocaleTimeString([], {hour:'numeric',minute:'2-digit'})}</div></div><div class="toolbar"><button class="secondary" data-action="route" data-action-args="%5B%22backup%22%5D">🛡 Backup Vault</button><button class="secondary" data-action="route" data-action-args="%5B%22ai%22%5D">✦ Ask Health Hub</button><button class="primary" data-action="route" data-action-args="%5B%22inbox%22%5D">＋ Add document</button></div></div>
<div class="grid grid-4">${[['People',d.stats.patients,'family records'],['Documents',d.stats.documents,'source files'],['Needs attention',d.stats.open_actions,'open tasks'],['AI review',d.stats.review_ready,'documents with proposals']].map(x=>`<div class="metric-card"><div class="metric-label">${x[0]}</div><div class="metric">${x[1]}</div><div class="metric-sub">${x[2]}</div></div>`).join('')}</div>
 <div class="section"><div class="section-head"><h2>People</h2><button class="ghost" data-action="route" data-action-args="%5B%22people%22%5D">Manage</button></div><div class="grid grid-3 people-grid">${d.people.map(p=>`<div class="card person-card" ${actionAttrs('route',['person',p.id], 'click')}><div class="relation">${esc(p.relation)}</div><h3>${esc(p.name)}</h3><div class="small muted">${esc(p.dashboard_summary||p.overview||'No current structured health summary is recorded.')}</div><div class="mini-row"><span>${p.doc_count} docs</span><span>${p.active_meds} active meds</span><span>${p.open_actions} tasks</span><span>Latest ${fmt(p.last_event)}</span></div></div>`).join('')||'<div class="empty">Add your first family member.</div>'}</div></div>
 <div class="grid grid-2 home-feed-grid"><div class="section"><div class="section-head"><h2>Recent inbox</h2><button class="ghost" data-action="route" data-action-args="%5B%22inbox%22%5D">View inbox</button></div><div class="card document-list-card">${d.inbox.map(docRow).join('')||'<div class="empty">No documents yet.</div>'}</div></div><div class="section"><div class="section-head"><h2>Next actions</h2><button class="ghost" data-action="route" data-action-args="%5B%22tasks%22%5D">View all</button></div><div class="card">${d.actions.map(actionHTML).join('')||'<div class="empty">No current tasks need attention.</div>'}</div></div></div>`}
async function home(){await refreshHome(false);startHomeAutoRefresh()}
async function inbox(){const docs=await api('/api/documents');inboxActiveTab='manual';$('#main').innerHTML=`<div class="page-head"><div><div class="eyebrow">Document inbox</div><h1>Add once. Organize with evidence.</h1><p>Upload the original document. For genuinely hard handwriting, add a companion transcription from yourself or another model beside it.</p></div></div>
<div class="inbox-tabs"><button class="inbox-tab active" data-inbox-tab="manual">Import document</button><button class="inbox-tab" data-inbox-tab="hub">Ready from Hub <em id="hubInboxTabCount"></em></button></div>
<div id="inboxManual">
<div class="inbox-columns"><div class="inbox-column"><div class="form-card inbox-import-card"><h2>Import document</h2><p>The original is always preserved as the primary source.</p><form id="uploadForm"><div class="form-grid"><label><span class="field-label">Person</span><select name="person_id" required>${personOptions()}</select></label><label><span class="field-label">Document date</span><input type="date" name="date" required></label></div><div class="form-grid"><label><span class="field-label">Title</span><input name="title" placeholder="Cardiology prescription, annual labs…"></label><label><span class="field-label">Document type</span><select name="doc_type"><option>Prescription / Visit</option><option>Diagnostic / Report</option><option>Summary / Brief</option><option>Certificate</option><option>Receipt / Bill</option><option selected>Other</option></select></label></div><label class="drop-zone"><span class="field-label"><b>Original document</b> — PDF, JPG, PNG, etc.</span><input type="file" name="file" required></label><div id="dragChipWrap" class="drag-chip-wrap hidden"><span id="dragChip" class="drag-chip" draggable="true">⠿ Drag this file into your AI chat</span><span class="small muted" id="dragChipName"></span></div><div class="companion-box"><div class="section-head"><div><b>Optional companion transcription</b><div class="small muted">Useful for terrible handwriting. It never replaces the original.</div></div></div><textarea name="companion_text" placeholder="Paste a literal transcription here, or attach a .txt/.md file below."></textarea><div class="form-grid"><label><span class="field-label">Or upload text file</span><input type="file" name="companion_file" accept=".txt,.md,.json"></label><label><span class="field-label">Text type</span><select name="companion_kind"><option value="literal_transcription">Literal transcription</option><option value="interpreted_transcription">Interpreted transcription</option><option value="structured_extraction">Structured extraction</option><option value="clinic_transcription">Clinic-provided transcription</option></select></label></div><div class="form-grid"><label><span class="field-label">Origin</span><select name="companion_origin"><option value="manual">Manual / personally checked</option><option value="external_ai">External frontier AI</option><option value="ocr_software">Other OCR software</option><option value="clinic">Clinic/provider</option><option value="other">Other</option></select></label><label><span class="field-label">Provider/model (optional)</span><input name="provider_model" placeholder="e.g. model name, or leave blank"></label></div></div><button class="primary" type="submit">Add to private vault</button></form></div></div>
<div class="inbox-column"><div class="notice warn"><b>For prescriptions:</b> don't force the system to guess unreadable medicine names. Store the original immediately; add a better transcription whenever you have one.</div><div class="card inbox-guide-card"><h2>What happens next</h2><ol class="muted"><li>Native text is extracted from digital PDFs when possible.</li><li>For scans or handwriting, you can run the local vision model.</li><li>The local organizer extracts candidate medicines, tests, visits and events.</li><li>Nothing enters the canonical record until you review and accept it.</li></ol></div><section class="inbox-documents"><div class="section-head"><h2>Documents</h2><span class="small muted">Open a document to parse, transcribe and review it.</span></div><div class="card document-list-card">${docs.slice(0,20).map(docRow).join('')||'<div class="empty">Your inbox is empty.</div>'}</div></section></div></div></div>
<div id="inboxHub" class="hidden"></div>`;
const f=$('#uploadForm');f.querySelector('[name=date]').value=new Date().toISOString().slice(0,10);f.onsubmit=async e=>{e.preventDefault();const btn=f.querySelector('button[type=submit]');await busy(btn,async()=>{const r=await fetch('/api/upload',{method:'POST',body:new FormData(f)});const d=await r.json();if(!r.ok)throw new Error(d.error||'Upload failed');toast(d.duplicate_of?'Stored. A possible duplicate already exists.':'Document stored');await openDocument(d.document_id)},'Storing…').catch(err)};$$('#main .inbox-tab').forEach(b=>b.onclick=()=>activateInboxTab(b.dataset.inboxTab));setupFileOpen();renderHubInboxTab()}
let inboxActiveTab='manual';
function activateInboxTab(name){inboxActiveTab=name;$$('#main .inbox-tab').forEach(b=>b.classList.toggle('active',b.dataset.inboxTab===name));const m=$('#inboxManual'),h=$('#inboxHub');if(m)m.classList.toggle('hidden',name!=='manual');if(h)h.classList.toggle('hidden',name!=='hub');if(name==='hub')renderHubInboxTab()}
function hubInboxRow(it){const name=(it.rel||'').split('\\').pop();return `<div class="hub-inbox-row" data-rel="${esc(it.rel)}"><div class="hub-inbox-info"><b title="${esc(it.rel)}">${esc(name)}</b><div class="small muted">${esc(it.person)} · ${it.size_mb!=null?Number(it.size_mb).toFixed(1)+' MB':''}${it.exists?'':' · <span class="danger-text">file missing on disk</span>'}</div></div><div class="hub-inbox-actions"><button class="secondary smallbtn" data-hub-prepare="${esc(it.rel)}" ${it.exists?'':'disabled'}>Prepare import</button><button class="ghost smallbtn" data-hub-open="${esc(it.path)}" ${it.exists?'':'disabled'}>Open original</button><button class="ghost smallbtn" data-hub-ignore="${esc(it.rel)}" title="Hide from this list (reversible)">Ignore</button></div></div>`}
async function renderHubInboxTab(){const box=$('#inboxHub');if(!box)return;box.innerHTML='<div class="loading">Checking Hub handoff…</div>';let d;try{d=await api('/api/hub/inbox')}catch(e){box.innerHTML=`<div class="notice danger" style="margin-top:16px"><b>Could not read the Hub handoff.</b><div>${esc(e.message||e)}</div></div>`;return}
const items=d.items||[],ignored=d.ignored||[];const cnt=$('#hubInboxTabCount');if(cnt)cnt.textContent=items.length?`(${items.length})`:'';
if(!items.length&&!ignored.length){box.innerHTML=`<div class="card" style="margin-top:16px;padding:26px;text-align:center"><div class="empty">Nothing staged from Hub right now.<div class="small muted" style="margin-top:6px">Drop documents into the MEGA Health watch folder, then run <b>hub health</b> or open Hub — they will appear here.</div></div></div>`;return}
const today=new Date().toISOString().slice(0,10);const readyCount=items.filter(x=>x.person_id&&x.exists).length;
box.innerHTML=`<div class="section" style="margin-top:16px"><div class="section-head"><h2>Recent docs ready to import</h2><div class="hub-inbox-head"><span class="small muted">Staged ${esc((d.generated||'').replace('T',' ').slice(0,16))}</span><button class="primary smallbtn" id="hubImportAll" ${readyCount>0?'':'disabled'} title="${readyCount>0?'Import every matched row directly into the vault':'Needs at least one row with a matched person'}">⇩ Import all ready (${readyCount})</button></div></div><div class="card document-list-card" id="hubInboxRows">${items.map(it=>hubInboxRow(it,today)).join('')||'<div class="empty">No documents waiting.</div>'}</div></div>
${ignored.length?`<section class="inbox-documents"><div class="section-head"><h2>Ignored from Hub</h2><span class="small muted">Hidden from the pending list. Restore any time.</span></div><div class="card document-list-card">${ignored.map(r=>`<div class="hub-ignored-row"><span class="small">${esc(r)}</span><button class="ghost smallbtn" data-hub-restore="${esc(r)}">Restore</button></div>`).join('')}</div></section>`:''}`;
box.querySelectorAll('[data-hub-prepare]').forEach(b=>{b.onclick=()=>{const it=items.find(x=>x.rel===b.dataset.hubPrepare);if(it)prepareHubImport(it)}});
box.querySelectorAll('[data-hub-open]').forEach(b=>{b.onclick=async()=>{try{window.open(await externalUrl('/api/hub/file?path='+encodeURIComponent(b.dataset.hubOpen)),'_blank')}catch(e){toast('Could not open original: '+(e.message||e))}}});
box.querySelectorAll('[data-hub-ignore]').forEach(b=>{b.onclick=async()=>{await api('/api/hub/inbox/ignore',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({rel:b.dataset.hubIgnore})});toast('Hidden from Hub list');await renderHubInboxTab()}});
const ia=$('#hubImportAll');if(ia)ia.onclick=async()=>{await busy(ia,async()=>{const today=new Date().toISOString().slice(0,10);const ready=items.filter(x=>x.person_id&&x.exists);let ok=0;for(const it of ready){try{await api('/api/hub/import',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({path:it.path,person_id:it.person_id,date:today,doc_type:'Other'})});ok++}catch(e){toast('Import failed: '+(e.message||e));break}}toast(ok?`Imported ${ok} document${ok>1?'s':''}`:'Nothing imported');await renderHubInboxTab()},'Importing all…').catch(err)};
box.querySelectorAll('[data-hub-restore]').forEach(b=>{b.onclick=async()=>{await api('/api/hub/inbox/restore',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({rel:b.dataset.hubRestore})});await renderHubInboxTab()}})}
let EXTERNAL_CAP=null;
async function externalUrl(path){if(!EXTERNAL_CAP){const r=await api('/api/auth/capability');EXTERNAL_CAP=r.token}return path+(path.includes('?')?'&':'?')+'token='+encodeURIComponent(EXTERNAL_CAP)}
let STAGED_DRAG_PATH=null;let lastStagedFile=null;
function stageForDrag(fi){const form=fi.closest('form');const hp=form&&form.querySelector('[name=hub_path]');if(hp&&hp.value){STAGED_DRAG_PATH=hp.value;return}const file=fi.files&&fi.files[0];if(!file||file===lastStagedFile)return;const fd=new FormData();fd.append('file',file,file.name);fetch('/api/preview/start',{method:'POST',body:fd}).then(r=>r.json()).then(d=>{if(d&&d.path){STAGED_DRAG_PATH=d.path;lastStagedFile=file}}).catch(()=>{})}
function syncFileOpen(){const fi=$('#uploadForm input[name=file]'),wrap=$('#dragChipWrap'),chip=$('#dragChip');if(!fi)return;const file=fi.files&&fi.files[0];if(wrap){wrap.classList.toggle('hidden',!file);if(file){const n=$('#dragChipName');if(n)n.textContent=file.name;stageForDrag(fi)}}if(chip){chip.onmousedown=e=>{if(STAGED_DRAG_PATH&&window.pywebview&&window.pywebview.api){e.preventDefault();window.pywebview.api.drag_file(STAGED_DRAG_PATH).catch(err=>toast('Could not start the drag: '+(err&&err.message?err.message:err)))}};chip.ondragstart=e=>{const f=fi.files&&fi.files[0];if(!f){e.preventDefault();return}const dt=e.dataTransfer;try{dt.items.add(f)}catch(_){}dt.setData('text/plain',f.name);dt.effectAllowed='copy'}}}
function setupFileOpen(){const fi=$('#uploadForm input[name=file]');if(!fi)return;fi.addEventListener('change',syncFileOpen);const zone=fi.closest('.drop-zone');if(zone){['dragenter','dragover'].forEach(ev=>zone.addEventListener(ev,e=>{e.preventDefault();zone.classList.add('drag-over')}));['dragleave','drop'].forEach(ev=>zone.addEventListener(ev,e=>{e.preventDefault();zone.classList.remove('drag-over')}));zone.addEventListener('drop',e=>{const dt=e.dataTransfer;if(dt&&dt.files&&dt.files.length){try{fi.files=dt.files}catch(_){}syncFileOpen();toast(dt.files.length>1?'One file at a time — first file selected':'File attached')}})}['dragover','drop'].forEach(ev=>document.addEventListener(ev,e=>e.preventDefault()))}
async function prepareHubImport(it){activateInboxTab('manual');const f=$('#uploadForm');if(!f)return;f.querySelector('[name=person_id]').value=it.person_id||'';f.querySelector('[name=date]').value=new Date().toISOString().slice(0,10);f.querySelector('[name=title]').value=(it.rel||'').split('\\').pop().replace(/\.[^.]+$/,'');f.querySelector('[name=doc_type]').value='Other';let hidden=f.querySelector('[name=hub_path]');if(!hidden){hidden=document.createElement('input');hidden.type='hidden';hidden.name='hub_path';f.appendChild(hidden)}hidden.value=it.path||'';STAGED_DRAG_PATH=it.path||null;const fi=f.querySelector('input[name=file]');try{const r=await fetch('/api/hub/file?path='+encodeURIComponent(it.path));if(!r.ok)throw new Error('HTTP '+r.status);const blob=await r.blob();const dt=new DataTransfer();dt.items.add(new File([blob],(it.rel||'document').split('\\').pop(),{type:blob.type||'application/octet-stream'}));fi.files=dt.files;toast('Staged in the form — open the original, add companion text if needed, then Import')}catch(e){toast('Could not attach staged file: '+(e.message||e))}syncFileOpen();f.scrollIntoView({behavior:'smooth',block:'start'})}
async function documents(){const ds=await api('/api/documents');$('#main').innerHTML=`<div class="page-head"><div><div class="eyebrow">Source vault</div><h1>Documents</h1><p>Every structured record should be traceable back to an original document or a clearly labeled user-provided source.</p></div><button class="primary" data-action="route" data-action-args="%5B%22inbox%22%5D">＋ Import document</button></div><div class="card document-list-card">${ds.map(docRow).join('')||'<div class="empty">No documents yet.</div>'}</div>`}
function previewHTML(d){const ext=(d.rel_path||'').split('.').pop().toLowerCase();if(['jpg','jpeg','png','webp','gif','bmp'].includes(ext))return `<img src="/file/${d.id}" alt="Original document">`;if(ext==='pdf')return `<iframe src="/file/${d.id}#toolbar=1"></iframe>`;return `<div class="preview-placeholder"><div><b>${esc(d.title)}</b><br><a class="btn smallbtn" href="/file/${d.id}" target="_blank">Open original</a></div></div>`}
function sourceCard(s){return `<div class="source-card ${s.is_preferred?'preferred':''}"><div class="source-head"><div><b>${esc(s.kind.replaceAll('_',' '))}</b> ${s.is_preferred?'<span class="badge documented">preferred input</span>':''}<div class="small muted">${esc(s.origin)}${s.provider_model?' · '+esc(s.provider_model):''} · ${badge(s.verification)}</div></div><div class="source-actions">${s.is_preferred?'':`<button class="secondary smallbtn" ${actionAttrs('setPreferred',[s.id,s.document_id], 'click')}>Use as preferred</button>`} <button class="ghost smallbtn danger-text source-delete-btn" ${actionAttrs('deleteTextSource',[s.id,s.document_id], 'click')} title="Delete text source" aria-label="Delete text source">✕</button></div></div><div class="source-text">${esc(s.content)}</div>${s.notes?`<div class="small muted source-notes">${esc(s.notes)}</div>`:''}</div>`}
function exceptionCard(p, did) {
  const isConflict = p.fact_type === 'conflict';
  const pairs = Object.entries(p.payload || {}).filter(([k, v]) => v !== null && v !== '' && v !== undefined && k !== 'reading_a' && k !== 'reading_b');
  const title = p.payload?.name || p.payload?.title || p.payload?.doctor || (isConflict ? 'Disputed interpretation / conflict' : p.fact_type.toUpperCase());
  const rel = p.reliability_state || (p.fact_type === 'conflict' ? 'red' : 'amber');
  const isRed = rel === 'red';
  const reason = p.auto_decision_reason || (isConflict ? 'Source text contains conflicting or disputed readings' : 'Requires clinical or user check before adding to record');

  let chips = '';
  if (isConflict) {
    const a = p.payload?.reading_a;
    const b = p.payload?.reading_b;
    chips = `
      <div class="exception-chips">
        ${a ? `<button class="quick-chip" ${actionAttrs('quickResolveConflict',[p.id,did,'reading_a',a], 'click')}>Use: ${esc(a)}</button>` : ''}
        ${b ? `<button class="quick-chip" ${actionAttrs('quickResolveConflict',[p.id,did,'reading_b',b], 'click')}>Use: ${esc(b)}</button>` : ''}
        <button class="quick-chip" ${actionAttrs('resolveConflict',[p.id,did], 'click')}>Custom resolution…</button>
        <button class="quick-chip danger-chip" ${actionAttrs('quickResolveConflict',[p.id,did,'no_fact',''], 'click')}>No reliable fact</button>
      </div>`;
  } else {
    chips = `
      <div class="exception-chips">
        <button class="quick-chip" ${actionAttrs('acceptProposal',[p.id,did], 'click')}>✓ Accept as-is</button>
        <button class="quick-chip" ${actionAttrs('editProposal',[p.id,did], 'click')}>✎ Correct / Edit</button>
        <button class="quick-chip danger-chip" ${actionAttrs('rejectProposal',[p.id,did], 'click')}>✕ Dismiss</button>
      </div>`;
  }

  const quote = p.source_quote ? `<div class="quote">“${esc(p.source_quote)}”</div>` : '';
  const evidenceSpan = p.source_start != null && p.source_end != null ? `<div class="small muted">Exact source span${p.source_text_source_id ? ` · TEXT-${esc(p.source_text_source_id)}` : ''}${p.source_page != null ? ` · page ${esc(p.source_page)}` : ''} · characters ${esc(p.source_start)}–${esc(p.source_end)}</div>` : '';
  const audit = p.was_edited ? `<details class="proposal-audit"><summary>Correction history</summary><div class="small muted">Edited ${esc(p.edited_at || '')}${p.edit_note ? ' · ' + esc(p.edit_note) : ''}</div><div class="label" style="margin-top:8px">Original AI proposal</div><pre>${esc(JSON.stringify(p.original_payload || {}, null, 2))}</pre></details>` : '';

  return `
    <div class="exception-card ${isRed ? 'red' : ''}">
      <div class="exception-card-head">
        <div>
          <div class="exception-field-title">
            <span>${esc(title)}</span>
            <span class="badge ${isRed ? 'needs_followup' : 'needs_confirmation'}">${esc(p.fact_type.toUpperCase())} · ${isRed ? 'DISPUTED / AMBIGUOUS' : 'NEEDS CHECK'}</span>
          </div>
          <div class="exception-reason">${esc(reason)}</div>
        </div>
      </div>
      ${pairs.length ? `<div class="proposal-json">${pairs.map(([k, v]) => `<div class="key">${esc(k.replaceAll('_', ' '))}</div><div>${esc(typeof v === 'object' ? JSON.stringify(v) : v)}</div>`).join('')}</div>` : ''}
      ${quote}${evidenceSpan}
      ${chips}
      ${audit}
    </div>`;
}

function verifiedFactsDrawer(proposals, did) {
  const verified = (proposals || []).filter(p => p.status === 'accepted');
  if (!verified.length) return '';

  return `
    <details class="verified-drawer" open>
      <summary class="verified-summary">
        <div class="verified-summary-main">
          <span>✓ Automatically verified facts (${verified.length})</span>
          <span class="small muted">Saved directly into health record</span>
        </div>
      </summary>
      <div class="verified-toolbar">
        <div class="verified-selection">
          <label class="inline-check">
            <input type="checkbox" id="selectAllVerified" ${actionAttrs('toggleSelectAllVerified',[did], 'change')}>
            <span>Select all (${verified.length})</span>
          </label>
          <span id="verifiedSelectedCount" class="small muted" style="display:none">0 selected</span>
        </div>
        <div class="verified-actions">
          <button type="button" id="deleteSelectedVerifiedBtn" class="ghost smallbtn danger-text" style="display:none" ${actionAttrs('batchDeleteSelectedVerified',[did], 'click')}>
            🗑 Delete Selected (<span id="deleteSelectedNum">0</span>)
          </button>
          <button type="button" class="ghost smallbtn danger-text" ${actionAttrs('clearAcceptedFacts',[did], 'click')} title="Remove all verified facts from this document">
            🗑 Remove All Accepted Facts
          </button>
        </div>
      </div>
      <div class="verified-table-wrap table-shell">
        <table class="verified-table data-table">
          <thead>
            <tr>
              <th class="check-col"></th>
              <th>Type</th>
              <th>Summary</th>
              <th>Supporting quote</th>
              <th class="actions-col">Actions</th>
            </tr>
          </thead>
          <tbody>
            ${verified.map(p => {
              const pairs = Object.entries(p.payload || {}).filter(([k, v]) => v !== null && v !== '' && v !== undefined && k !== 'notes');
              const summary = pairs.map(([k, v]) => `${k.replaceAll('_', ' ')}: ${typeof v === 'object' ? JSON.stringify(v) : v}`).join(' · ');
              const canonicalType = p.canonical_entity_type || p.fact_type;
              const canonicalId = p.canonical_entity_id;
              return `
                <tr>
                  <td class="check-col" data-label="Select">
                    <input type="checkbox" class="verified-item-check" value="${p.id}" ${actionAttrs('updateVerifiedSelectionState',[did], 'change')}>
                  </td>
                  <td data-label="Type"><b>${esc(p.fact_type.toUpperCase())}</b></td>
                  <td class="cell-primary" data-label="Summary">${esc(summary || 'Saved')}</td>
                  <td data-label="Supporting quote"><small class="muted">“${esc(p.source_quote || 'From document')}”</small></td>
                  <td class="cell-actions actions-col" data-label="Actions">
                    <div class="table-actions">
                      ${canonicalId ? `<button class="ghost smallbtn" ${actionAttrs('editCanonicalModal',[canonicalType,canonicalId,p.payload || {}], 'click')}>Edit</button><button class="ghost smallbtn" ${actionAttrs('viewRevisionsModal',[canonicalType,canonicalId,p.payload?.name || p.payload?.title || p.fact_type], 'click')}>History</button>` : ''}
                      <button class="ghost smallbtn danger-text" ${actionAttrs('deleteAcceptedFact',[p.id,did,canonicalType,canonicalId || null], 'click')} title="Delete this accepted fact from the health record">Delete</button>
                    </div>
                  </td>
                </tr>`;
            }).join('')}
          </tbody>
        </table>
      </div>
    </details>`;
}

function toggleSelectAllVerified(did, checked) {
  $$('.verified-item-check').forEach(cb => { cb.checked = checked; });
  updateVerifiedSelectionState(did);
}

function updateVerifiedSelectionState(did) {
  const selected = $$('.verified-item-check:checked');
  const count = selected.length;
  const total = $$('.verified-item-check').length;
  const selectAll = $('#selectAllVerified');
  if (selectAll) selectAll.checked = total > 0 && count === total;

  const countLabel = $('#verifiedSelectedCount');
  const deleteBtn = $('#deleteSelectedVerifiedBtn');
  const numSpan = $('#deleteSelectedNum');

  if (countLabel) {
    countLabel.textContent = `${count} selected`;
    countLabel.style.display = count > 0 ? 'inline' : 'none';
  }
  if (deleteBtn) {
    deleteBtn.style.display = count > 0 ? 'inline-block' : 'none';
  }
  if (numSpan) {
    numSpan.textContent = count;
  }
}

async function batchDeleteSelectedVerified(did) {
  const ids = $$('.verified-item-check:checked').map(cb => Number(cb.value)).filter(Boolean);
  if (!ids.length) return toast('No items selected');
  if (!confirm(`Are you sure you want to delete the ${ids.length} selected fact(s)? They will be removed from this document and the health record.`)) return;
  try {
    await post(`/api/document/${did}/proposals/clear`, { proposal_ids: ids });
    toast(`Deleted ${ids.length} fact(s)`);
    openDocument(did);
  } catch (e) {
    err(e);
  }
}

async function clearAcceptedFacts(did) {
  if (!confirm('Are you sure you want to remove ALL accepted facts from this document? The records will be deleted from the health record and logged in revision history.')) return;
  try {
    await post(`/api/document/${did}/proposals/clear`, { scope: 'accepted' });
    toast('All accepted facts removed from document');
    openDocument(did);
  } catch (e) {
    err(e);
  }
}

async function clearPendingProposals(did) {
  if (!confirm('Are you sure you want to dismiss all pending exception proposals for this document?')) return;
  try {
    await post(`/api/document/${did}/proposals/clear`, { scope: 'pending' });
    toast('Pending proposals dismissed');
    openDocument(did);
  } catch (e) {
    err(e);
  }
}

async function resetDocumentExtractions(did) {
  if (!confirm('Warning: This will delete ALL verified facts and pending proposals from this document, and reset its extraction state. Are you sure?')) return;
  try {
    await post(`/api/document/${did}/proposals/clear`, { scope: 'all' });
    toast('Document extractions reset completely');
    openDocument(did);
  } catch (e) {
    err(e);
  }
}

async function deleteDocument(did, title, navigateBack) {
  const factsMsg = `\n\nThis will also permanently delete any verified health facts (medications, conditions, tests, visits) that were extracted from this document.`;
  if (!confirm(`Delete document "${title || did}"?${factsMsg}\n\nThis cannot be undone.`)) return;
  try {
    const r = await post(`/api/document/${did}/delete`, { delete_facts: true });
    const msg = [`Document deleted.`];
    if (r.deleted_facts > 0) msg.push(`${r.deleted_facts} associated health record(s) removed.`);
    toast(msg.join(' '));
    if (navigateBack) route('documents');
    else {
      // Refresh whichever list is currently shown
      const view = state.currentView;
      if (view === 'person' && state.currentPerson) await person(state.currentPerson);
      else await route('documents');
    }
  } catch (e) { err(e); }
}

async function openDocument(id) {
  setNav('documents');
  state.currentView = 'documents';
  const d = await api('/api/document/' + id);
  const stats = d.stats || {};
  const autoCount = stats.auto_accepted_count || 0;
  const pendingCount = stats.pending_count || 0;
  const amberCount = stats.amber_count || 0;
  const redCount = stats.red_count || 0;
  const pendingProposals = (d.proposals || []).filter(p => p.status === 'proposed');
  const linkedPeople = d.people || [];

  $('#main').innerHTML = `
    <div class="page-head">
      <div>
        <div class="eyebrow">${esc(d.doc_type)}</div>
        <h1>${esc(d.title)}</h1>
        <p>${esc(linkedPeople.map(person => person.name).join(', ') || d.primary_person || '')} · ${fmt(d.date)} · ${badge(d.processing_status)}${d.page_count ? ` · ${d.processed_pages || d.page_count} of ${d.page_count} page(s)` : ''}</p>
      </div>
      <div class="toolbar">
        <button class="secondary" ${actionAttrs('addDocumentFactModal',[d.id], 'click')}>＋ Correct / Add fact</button>
        <button class="secondary" ${actionAttrs('manageDocumentPeople',[d.id], 'click')}>People mentioned (${linkedPeople.length || 1})</button>
        <a class="btn" href="/file/${d.id}" target="_blank">Open original</a>
        <button class="secondary" data-action="route" data-action-args="%5B%22documents%22%5D">Back</button>
        <button class="ghost" id="deleteDocBtn" style="color:var(--danger,#c53030)" title="Permanently delete this document and its extracted facts">🗑 Delete</button>
      </div>
    </div>
    <div class="split-pane">
      <div class="preview-card">${previewHTML(d)}</div>
      <div>
        <div class="card">
          <div class="section-head">
            <h2>Analyze & Organize</h2>
            <span>${badge(d.verification)}</span>
          </div>
          <div class="small muted" style="margin-bottom:14px">
            Unified pipeline: extracts text from all pages, extracts structured facts, verifies source quotes, and auto-promotes reliable facts.
          </div>
          <div class="toolbar">
            <button class="primary" id="analyzeBtn" style="font-weight:700;font-size:14px;padding:10px 18px">⚡ Analyze Document</button>
            <button class="ghost" ${actionAttrs('addCompanion',[d.id], 'click')}>＋ Companion text</button>
          </div>
          <div id="extractProgress" class="notice" style="display:none;margin-top:12px"></div>
          
          <details class="advanced-pipeline">
            <summary>Advanced manual tools</summary>
            <div class="advanced-pipeline-body">
              <button class="secondary smallbtn" id="nativeBtn">Extract PDF text</button>
              <button class="secondary smallbtn" id="visionBtn">Vision OCR transcription</button>
              <button class="secondary smallbtn" id="extractBtn">Extract facts only</button>
              <button class="ghost smallbtn" style="color:var(--danger,#c53030)" ${actionAttrs('resetDocumentExtractions',[d.id], 'click')} title="Reset all extractions and verified facts for this document">🗑 Reset All Extracted Facts</button>
            </div>
          </details>
        </div>

        ${(autoCount > 0 || pendingCount > 0) ? `
          <div class="exception-summary" style="margin-top:16px">
            <div class="exception-summary-head">
              <h3>${autoCount} fact${autoCount === 1 ? '' : 's'} saved automatically · ${pendingCount} item${pendingCount === 1 ? '' : 's'} need attention</h3>
            </div>
            <div class="exception-metrics">
              <span class="exception-metric green">✓ ${autoCount} Verified</span>
              ${amberCount ? `<span class="exception-metric amber">⚠ ${amberCount} Needs check</span>` : ''}
              ${redCount ? `<span class="exception-metric red">✕ ${redCount} Disputed / Ambiguous</span>` : ''}
            </div>
          </div>` : ''}

        <div class="section">
          <div class="section-head">
            <div>
              <h2>Exception Queue</h2>
              <span class="small muted">Items requiring your confirmation or clarification.</span>
            </div>
            ${pendingProposals.length > 0 ? `
              <button type="button" class="ghost smallbtn" style="color:var(--danger,#c53030)" ${actionAttrs('clearPendingProposals',[d.id], 'click')}>
                Dismiss All Pending (${pendingProposals.length})
              </button>` : ''}
          </div>
          ${pendingProposals.map(p => exceptionCard(p, d.id)).join('') || '<div class="empty">✓ All medical facts in this document have been verified and saved.</div>'}
        </div>

        ${verifiedFactsDrawer(d.proposals, d.id)}

        <div class="section">
          <div class="section-head">
            <h2>Text sources (${d.text_sources.length})</h2>
            <span class="small muted">Authoritative text extracted from the document.</span>
          </div>
          ${d.text_sources.map(sourceCard).join('') || '<div class="empty">No transcription yet. Click Analyze Document to process.</div>'}
        </div>
      </div>
    </div>`;

  $('#analyzeBtn').onclick = e => busy(e.currentTarget, () => runDocumentAnalysis(d.id), 'Analyzing…').catch(err);
  $('#nativeBtn').onclick = e => busy(e.currentTarget, async () => {
    try {
      const r = await post(`/api/document/${d.id}/native-text`);
      if (!r.ok) toast(`No native text: ${r.reason}`);
      else toast(`Extracted ${r.text_chars} characters`);
      openDocument(d.id);
    } catch (x) { err(x); }
  }, 'Extracting…');
  $('#visionBtn').onclick = e => busy(e.currentTarget, async () => {
    try {
      toast('Starting vision model…', 5000);
      const r = await post(`/api/document/${d.id}/vision`);
      toast(`Transcribed ${r.pages} page(s)`);
      openDocument(d.id);
    } catch (x) { err(x); }
  }, 'Transcribing…');
  $('#extractBtn').onclick = e => busy(e.currentTarget, () => runDocumentAnalysis(d.id), 'Extracting…').catch(err);
  $('#deleteDocBtn').onclick = () => deleteDocument(d.id, d.title, true);

  const activeJob = state.extractionJobs[d.id];
  if (activeJob) api(`/api/extraction-job/${activeJob}`).then(showExtractionProgress).catch(() => {});
}

async function manageDocumentPeople(documentId) {
  try {
    const document = await api(`/api/document/${documentId}`);
    const linked = new Set((document.people || []).map(person => Number(person.id)));
    const primaryId = Number(document.primary_person_id);
    const choices = state.people.map(person => {
      const isPrimary = Number(person.id) === primaryId;
      return `<label class="pick-opt ${linked.has(Number(person.id)) ? 'picked' : ''}">
        <input type="checkbox" name="person_id" value="${person.id}" ${linked.has(Number(person.id)) ? 'checked' : ''} ${isPrimary ? 'disabled' : ''}>
        <b>${esc(person.name)}</b> <span class="small muted">${esc(person.relation)}${isPrimary ? ' · primary' : ''}</span>
      </label>`;
    }).join('');
    modal('People mentioned in this document', `<form id="documentPeopleForm">
      <p class="small muted">Link every family member whose health information appears in this source. The primary person remains linked.</p>
      <div class="pick-list">${choices}</div>
      <div class="toolbar" style="margin-top:14px"><button class="primary" type="submit">Save people</button><button class="ghost" type="button" data-action="closeModal">Cancel</button></div>
    </form>`);
    const form = $('#documentPeopleForm');
    form.querySelectorAll('input[name=person_id]').forEach(input => {
      input.onchange = () => input.closest('.pick-opt')?.classList.toggle('picked', input.checked);
    });
    form.onsubmit = async event => {
      event.preventDefault();
      const personIds = [...form.querySelectorAll('input[name=person_id]:checked')].map(input => Number(input.value));
      personIds.push(primaryId);
      const button = form.querySelector('button[type=submit]');
      await busy(button, () => post(`/api/document/${documentId}/people`, {person_ids: [...new Set(personIds)]}), 'Saving…');
      closeModal();
      toast('Document people updated');
      await openDocument(documentId);
    };
  } catch (error) {
    err(error);
  }
}

function showExtractionProgress(s) {
  if (!s) return;
  const status = s.status || '';
  const msg = s.message || s.error || '';
  const btn = $('#analyzeBtn');
  if (status === 'running') {
    if (btn) btn.textContent = msg ? `Analyzing… ${msg}` : 'Analyzing…';
    toast(msg || 'Analysis running…', 2000);
  } else if (status === 'completed') {
    if (btn) { btn.textContent = '⚡ Analyze Document'; btn.disabled = false; }
  } else if (status === 'error') {
    if (btn) { btn.textContent = '⚡ Analyze Document'; btn.disabled = false; }
    toast(`Error: ${msg}`, 4000);
  } else if (status === 'cancelled') {
    if (btn) { btn.textContent = '⚡ Analyze Document'; btn.disabled = false; }
  }
}

async function runDocumentAnalysis(did) {
  toast('Starting unified document analysis…', 4000);
  const start = await post(`/api/document/${did}/analyze/start`);
  const jid = Number(start.job_id);
  state.extractionJobs[did] = jid;
  showExtractionProgress(start);
  for (;;) {
    await new Promise(r => setTimeout(r, 900));
    const s = await api(`/api/extraction-job/${jid}`);
    showExtractionProgress(s);
    if (s.status === 'completed') {
      delete state.extractionJobs[did];
      const r = s.result || {};
      toast(`Analysis complete: ${r.auto_accepted || 0} facts saved automatically, ${r.pending_count || 0} in exception queue`, 4500);
      await openDocument(did);
      return r;
    }
    if (s.status === 'cancelled') {
      delete state.extractionJobs[did];
      toast('Analysis cancelled. Existing records preserved.', 4200);
      return null;
    }
    if (s.status === 'error') {
      delete state.extractionJobs[did];
      throw new Error(s.error || 'Document analysis failed');
    }
  }
}

async function quickResolveConflict(id, did, decision, text) {
  try {
    await post(`/api/proposal/${id}/resolve`, { decision, resolution_text: text || null, note: 'One-click decision chip' });
    toast('Decision saved');
    openDocument(did);
  } catch (e) {
    err(e);
  }
}

async function acceptProposal(id, did) {
  try {
    await post(`/api/proposal/${id}/accept`, {});
    toast('Fact accepted and saved');
    openDocument(did);
  } catch (e) {
    err(e);
  }
}

async function rejectProposal(id, did) {
  try {
    await post(`/api/proposal/${id}/reject`, {});
    toast('Proposal dismissed');
    openDocument(did);
  } catch (e) {
    err(e);
  }
}

async function editProposal(id, did) {
  try {
    const d = await api('/api/document/' + did);
    const p = (d.proposals || []).find(x => x.id === id);
    if (!p) throw new Error('Proposal not found');
    const pl = p.payload || {};
    const ft = p.fact_type;

    let fields = '';
    if (ft === 'medication') {
      fields = `
        <label><span class="field-label">Medicine name</span><input name="name" required value="${esc(pl.name || '')}"></label>
        <div class="form-grid">
          <label><span class="field-label">Strength</span><input name="strength" value="${esc(pl.strength || '')}"></label>
          <label><span class="field-label">Schedule / frequency</span><input name="schedule" value="${esc(pl.schedule || '')}"></label>
        </div>
        <div class="form-grid">
          <label><span class="field-label">Duration</span><input name="duration" value="${esc(pl.duration || '')}"></label>
          <label><span class="field-label">Status</span>
            <select name="status">
              ${lifecycleOptions('medication', pl.status || 'needs_confirmation', {all:true})}
            </select>
          </label>
        </div>
        <label><span class="field-label">Reason / indication</span><input name="reason" value="${esc(pl.reason || '')}"></label>`;
    } else if (ft === 'test') {
      fields = `
        <label><span class="field-label">Test name</span><input name="name" required value="${esc(pl.name || '')}"></label>
        <div class="form-grid">
          <label><span class="field-label">Date</span><input name="test_date" type="date" value="${esc(pl.test_date || d.date || '')}"></label>
          <label><span class="field-label">Status</span><select name="status">${lifecycleOptions('test', pl.status || ((pl.result_value||pl.result_text)?'completed':'ordered'), {all:true})}</select></label>
          <label><span class="field-label">Result value</span><input name="result_value" value="${esc(pl.result_value || '')}"></label>
          <label><span class="field-label">Unit</span><input name="unit" value="${esc(pl.unit || '')}"></label>
        </div>
        <label><span class="field-label">Result text / interpretation</span><textarea name="result_text">${esc(pl.result_text || '')}</textarea></label>`;
    } else if (ft === 'condition') {
      fields = `
        <label><span class="field-label">Condition / Problem name</span><input name="name" required value="${esc(pl.name || '')}"></label>
        <div class="form-grid">
          <label><span class="field-label">Onset date</span><input name="onset_date" type="date" value="${esc(pl.onset_date || '')}"></label>
          <label><span class="field-label">Status</span>
            <select name="status">
              ${lifecycleOptions('condition', pl.status || 'active', {all:true})}
            </select>
          </label>
        </div>
        <label><span class="field-label">Notes</span><textarea name="notes">${esc(pl.notes || '')}</textarea></label>`;
    } else if (ft === 'visit') {
      fields = `
        <div class="form-grid">
          <label><span class="field-label">Visit date</span><input name="visit_date" type="date" value="${esc(pl.visit_date || d.date || '')}"></label>
          <label><span class="field-label">Doctor</span><input name="doctor" value="${esc(pl.doctor || '')}"></label>
          <label><span class="field-label">Specialty</span><input name="specialty" value="${esc(pl.specialty || '')}"></label>
        </div>
        <label><span class="field-label">Reason / Complaint</span><input name="reason" value="${esc(pl.reason || '')}"></label>
        <label><span class="field-label">Findings</span><textarea name="findings">${esc(pl.findings || '')}</textarea></label>
        <label><span class="field-label">Plan</span><textarea name="plan">${esc(pl.plan || '')}</textarea></label>`;
    } else {
      fields = `
        <label><span class="field-label">Title / Name</span><input name="title" required value="${esc(pl.title || pl.name || '')}"></label>
        <label><span class="field-label">Date</span><input name="event_date" type="date" value="${esc(pl.event_date || pl.due_date || d.date || '')}"></label>
        <label><span class="field-label">Summary / Notes</span><textarea name="summary">${esc(pl.summary || pl.notes || '')}</textarea></label>`;
    }

    modal(`Edit ${esc(ft.toUpperCase())} Proposal`, `
      <div class="notice">Correct details extracted from the document before saving.</div>
      <form id="editProposalForm">
        ${fields}
        <label><span class="field-label">Edit note (optional)</span>
          <input name="edit_note" placeholder="e.g. Corrected medicine name from handwriting">
        </label>
        <button class="primary" style="margin-top:10px">Save Corrections</button>
      </form>`);

    $('#editProposalForm').onsubmit = async e => {
      e.preventDefault();
      const form = e.target;
      const data = Object.fromEntries(new FormData(form).entries());
      const edit_note = data.edit_note;
      delete data.edit_note;
      try {
        await post(`/api/proposal/${id}/edit`, { payload: data, edit_note });
        closeModal();
        toast('Corrections saved');
        openDocument(did);
      } catch (x) { err(x); }
    };
  } catch (x) { err(x); }
}

function resolveConflict(id, did) {
  modal('Resolve Conflict', `
    <div class="notice">Enter the correct reading to use for this conflicting fact.</div>
    <form id="resolveForm">
      <label><span class="field-label">Correct value</span>
        <input name="resolution_text" required placeholder="Enter the correct reading…">
      </label>
      <label><span class="field-label">Note (optional)</span>
        <input name="note" placeholder="e.g. Confirmed from original document">
      </label>
      <button class="primary">Save resolution</button>
    </form>`);
  $('#resolveForm').onsubmit = async e => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.target).entries());
    try {
      await post(`/api/proposal/${id}/resolve`, { decision: 'custom', resolution_text: data.resolution_text, note: data.note || null });
      closeModal();
      toast('Conflict resolved');
      openDocument(did);
    } catch (x) { err(x); }
  };
}

function addCompanion(did) {
  modal('Add Companion Text / Transcription', `
    <div class="notice">
      Provide a transcription or clinical text for this document. It will be stored as an authoritative text source and can be used for automated fact extraction.
    </div>
    <form id="companionForm">
      <label>
        <span class="field-label">Transcription / Text content</span>
        <textarea name="content" id="companionContent" required rows="10" placeholder="Paste full transcription, prescription items, lab readings, or clinical note here…"></textarea>
      </label>
      <div class="form-grid">
        <label>
          <span class="field-label">Or load from text file</span>
          <input type="file" id="companionFile" accept=".txt,.md,.json,.csv">
        </label>
        <label>
          <span class="field-label">Text type</span>
          <select name="kind">
            <option value="literal_transcription" selected>Literal transcription</option>
            <option value="interpreted_transcription">Interpreted transcription</option>
            <option value="structured_extraction">Structured extraction</option>
            <option value="clinic_transcription">Clinic-provided text</option>
          </select>
        </label>
      </div>
      <div class="form-grid">
        <label>
          <span class="field-label">Origin / source</span>
          <select name="origin">
            <option value="manual" selected>Manual / personally verified</option>
            <option value="external_ai">External frontier AI (Claude, GPT-4o, Gemini)</option>
            <option value="ocr_software">Other OCR software</option>
            <option value="clinic">Clinic / Hospital portal</option>
            <option value="other">Other</option>
          </select>
        </label>
        <label>
          <span class="field-label">Provider / model name (optional)</span>
          <input name="provider_model" placeholder="e.g. Claude 3.5 Sonnet, GPT-4o, Dr. Note">
        </label>
      </div>
      <div class="form-grid">
        <label style="display:flex;align-items:center;gap:8px;cursor:pointer;margin-top:8px">
          <input type="checkbox" name="is_preferred" value="1" checked style="width:auto">
          <span><b>Use as preferred input for Analysis</b></span>
        </label>
      </div>
      <label>
        <span class="field-label">Notes (optional)</span>
        <input name="notes" placeholder="e.g. Re-transcribed handwriting for unclear medicine lines">
      </label>
      <button class="primary" type="submit" style="margin-top:12px">Save Companion Text</button>
    </form>
  `);

  const fileInput = $('#companionFile');
  if (fileInput) {
    fileInput.onchange = e => {
      const file = e.target.files?.[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = evt => {
        const text = evt.target?.result;
        if (text) $('#companionContent').value = text;
      };
      reader.readAsText(file);
    };
  }

  const form = $('#companionForm');
  form.onsubmit = async e => {
    e.preventDefault();
    const btn = form.querySelector('button[type=submit]');
    await busy(btn, async () => {
      const data = Object.fromEntries(new FormData(form).entries());
      data.is_preferred = form.querySelector('[name=is_preferred]').checked ? 1 : 0;
      await post(`/api/document/${did}/companion`, data);
      closeModal();
      toast('Companion text saved');
      openDocument(did);
    }, 'Saving…').catch(err);
  };
}

async function setPreferred(sid, did) {
  try {
    await post(`/api/text-source/${sid}/preferred`);
    toast('Preferred text source updated');
    openDocument(did);
  } catch (e) {
    err(e);
  }
}

async function deleteTextSource(sid, did) {
  if (!confirm('Delete this text source?')) return;
  try {
    await post(`/api/text-source/${sid}/delete`);
    toast('Text source deleted');
    openDocument(did);
  } catch (e) {
    err(e);
  }
}

function addDocumentFactModal(did) {
  modal('Correct / Add Fact', `
    <div class="notice">Enter a verified medical fact directly from this document into the health record.</div>
    <form id="addFactForm">
      <div class="form-grid">
        <label>
          <span class="field-label">Fact type</span>
          <select name="fact_type" id="addFactType">
            <option value="medication">Medication</option>
            <option value="test">Lab Test / Result</option>
            <option value="condition">Diagnosis / Condition</option>
            <option value="visit">Clinical Visit</option>
            <option value="timeline">Timeline Event</option>
          </select>
        </label>
        <label>
          <span class="field-label">Person</span>
          <select name="person_id">${personOptions()}</select>
        </label>
      </div>
      <div id="addFactDynamicFields"></div>
      <label>
        <span class="field-label">Supporting quote or note</span>
        <input name="source_quote" placeholder="Exact quote from document">
      </label>
      <label>
        <span class="field-label">Provenance note</span>
        <input name="provenance" value="From this document" placeholder="Reason or origin">
      </label>
      <button class="primary">Save to health record</button>
    </form>`);

  const form = $('#addFactForm');
  const typeSelect = $('#addFactType');
  const fieldsDiv = $('#addFactDynamicFields');

  function renderFields() {
    const t = typeSelect.value;
    if (t === 'medication') {
      fieldsDiv.innerHTML = `
        <div class="form-grid">
          <label><span class="field-label">Medicine name</span><input name="name" required placeholder="e.g. Metformin"></label>
          <label><span class="field-label">Strength</span><input name="strength" placeholder="e.g. 500 mg"></label>
        </div>
        <div class="form-grid">
          <label><span class="field-label">Schedule / Dose</span><input name="schedule" placeholder="e.g. 1 tab twice daily"></label>
          <label><span class="field-label">Status</span><select name="status">${lifecycleOptions('medication','active',{all:true})}</select></label>
        </div>`;
    } else if (t === 'test') {
      fieldsDiv.innerHTML = `
        <div class="form-grid">
          <label><span class="field-label">Test name</span><input name="name" required placeholder="e.g. HbA1c"></label>
          <label><span class="field-label">Date</span><input name="test_date" type="date"></label>
          <label><span class="field-label">Status</span><select name="status">${lifecycleOptions('test','ordered',{all:true})}</select></label>
        </div>
        <div class="form-grid">
          <label><span class="field-label">Result value</span><input name="result_value" placeholder="e.g. 6.8"></label>
          <label><span class="field-label">Unit</span><input name="unit" placeholder="e.g. %"></label>
        </div>
        <label><span class="field-label">Result notes / text</span><input name="result_text" placeholder="e.g. Normal or findings"></label>`;
    } else if (t === 'condition') {
      fieldsDiv.innerHTML = `
        <div class="form-grid">
          <label><span class="field-label">Condition name</span><input name="name" required placeholder="e.g. Type 2 Diabetes"></label>
          <label><span class="field-label">Status</span><select name="status">${lifecycleOptions('condition','active',{all:true})}</select></label>
        </div>
        <label><span class="field-label">Onset date</span><input name="onset_date" type="date"></label>
        <label><span class="field-label">Notes</span><textarea name="notes"></textarea></label>`;
    } else if (t === 'visit') {
      fieldsDiv.innerHTML = `
        <div class="form-grid">
          <label><span class="field-label">Visit date</span><input name="visit_date" type="date" required></label>
          <label><span class="field-label">Doctor</span><input name="doctor" placeholder="Dr. Name"></label>
        </div>
        <label><span class="field-label">Reason for visit</span><input name="reason" placeholder="e.g. Annual checkup"></label>
        <label><span class="field-label">Findings</span><textarea name="findings"></textarea></label>
        <label><span class="field-label">Plan</span><textarea name="plan"></textarea></label>`;
    } else {
      fieldsDiv.innerHTML = `
        <div class="form-grid">
          <label><span class="field-label">Event date</span><input name="event_date" type="date" required></label>
          <label><span class="field-label">Event type</span><input name="event_type" value="Note" placeholder="e.g. Procedure, Admission"></label>
        </div>
        <label><span class="field-label">Title</span><input name="title" required placeholder="Event title"></label>
        <label><span class="field-label">Summary</span><textarea name="summary"></textarea></label>`;
    }
  }

  typeSelect.onchange = renderFields;
  renderFields();

  form.onsubmit = async e => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(form).entries());
    const factType = data.fact_type;
    const personId = data.person_id;
    const sourceQuote = data.source_quote;
    const provenance = data.provenance;
    delete data.fact_type;
    delete data.person_id;
    delete data.source_quote;
    delete data.provenance;

    try {
      await post(`/api/document/${did}/fact/add`, {
        fact_type: factType,
        person_id: personId,
        source_quote: sourceQuote,
        provenance,
        payload: data,
      });
      closeModal();
      toast('Fact saved directly to health record');
      openDocument(did);
    } catch (x) {
      err(x);
    }
  };
}

function editCanonicalModal(entityType, entityId, currentData = {}) {
  const fields = Object.entries(currentData).filter(([k]) => !['id', 'created_at', 'person_id', 'source_document_id', 'source_text_source_id', 'order_source_document_id', 'result_source_document_id', 'verification'].includes(k) && !(entityType==='medication'&&k==='status')).map(([k, v]) => {
    const long = String(v ?? '').length > 60 || ['notes', 'summary', 'findings', 'plan', 'result_text'].includes(k);
    const statusField = k === 'status' && lifecycleInfo(entityType);
    return `
      <label class="proposal-edit-field">
        <span class="field-label">${esc(k.replaceAll('_', ' '))}</span>
        ${statusField ? `<select name="status">${lifecycleOptions(entityType, String(v||''))}</select>` : (long ? `<textarea name="${esc(k)}">${esc(String(v ?? ''))}</textarea>` : `<input name="${esc(k)}" value="${esc(String(v ?? ''))}">`)}
      </label>`;
  }).join('');

  modal(`Edit ${entityType.toUpperCase()} Record`, `
    <div class="notice">Any changes will be saved to the canonical record and recorded in the audit history.${entityType==='medication'?'<div class="small" style="margin-top:5px">For routine course completion, early stopping, or holding several medicines, use <b>Finish / update course</b> instead. This editor is for correcting the recorded medication details.</div>':''}</div>
    <form id="canonicalEditForm">
      <div class="proposal-edit-grid">${fields}</div>
      <label style="margin-top:12px">
        <span class="field-label">Reason for change</span>
        <input name="change_reason" placeholder="e.g. Corrected dose based on page 2" required>
      </label>
      <button class="primary" style="margin-top:12px">Save changes</button>
    </form>`);

  const form = $('#canonicalEditForm');
  form.onsubmit = async e => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(form).entries());
    const reason = data.change_reason;
    delete data.change_reason;
    try {
      await post(`/api/canonical/${entityType}/${entityId}/edit`, { payload: data, change_reason: reason });
      closeModal();
      toast('Record updated and revision logged');
      if (state.currentView === 'person' && state.currentPerson) person(state.currentPerson);
      else if (state.currentView === 'documents') route('documents');
    } catch (x) {
      err(x);
    }
  };
}

async function viewRevisionsModal(entityType, entityId, label) {
  try {
    const revs = await api(`/api/canonical/${entityType}/${entityId}/revisions`);
    modal(`Audit History: ${esc(label || entityType)}`, `
      <div class="small muted">Complete record of additions and modifications.</div>
      <div class="revision-history-list">
        ${revs.map(r => `
          <div class="revision-item">
            <div class="revision-item-head">
              <b>${esc(r.actor || 'user')} · ${esc(r.change_reason || 'Edited')}</b>
              <span>${esc(r.created_at || '')}</span>
            </div>
            ${r.before ? `
              <div class="revision-diff">
                <div><small class="muted">BEFORE</small><pre>${esc(JSON.stringify(r.before, null, 2))}</pre></div>
                <div><small class="muted">AFTER</small><pre>${esc(JSON.stringify(r.after, null, 2))}</pre></div>
              </div>` : `
              <div style="margin-top:4px"><small class="muted">INITIAL ENTRY</small><pre style="margin:2px 0;background:#fff;border:1px solid var(--line);padding:6px;border-radius:6px;max-height:100px;overflow:auto">${esc(JSON.stringify(r.after, null, 2))}</pre></div>`}
          </div>`).join('') || '<div class="empty">No revisions recorded yet.</div>'}
      </div>`);
  } catch (x) {
    err(x);
  }
}

async function deleteAcceptedFact(propId, docId, canonicalType, canonicalId) {
  if (!confirm('Are you sure you want to delete this fact? It will be removed from the health record and this document.')) return;
  try {
    await post(`/api/proposal/${propId}/delete`);
    toast('Fact deleted from health record');
    openDocument(docId);
  } catch (e) {
    err(e);
  }
}

async function deleteCanonicalModal(entityType, entityId, label) {
  if (!confirm(`Are you sure you want to delete "${label}"? This will remove it from the patient's records and log an audit revision.`)) return;
  try {
    await post(`/api/canonical/${entityType}/${entityId}/delete`, { reason: 'Deleted by user from records' });
    toast(`Deleted ${entityType}`);
    if (state.currentPerson) {
      person(state.currentPerson, state.currentPersonTab || 'overview');
    } else {
      route(state.currentView, state.currentPerson);
    }
  } catch (e) {
    err(e);
  }
}

async function deletePersonModal(personId, personName) {
  const pid = Number(personId);
  const name = personName || 'this person';
  modal('Remove person', `
    <div class="notice danger" style="margin-bottom:14px">
      <b>Are you sure you want to remove ${esc(name)}?</b>
      <div style="margin-top:6px">This will remove this person from your family workspace along with their assigned conditions, medications, tests, visits, timeline records, and tasks.</div>
    </div>
    <p class="small muted">Source documents will remain safely in your vault.</p>
    <div class="toolbar" style="margin-top:16px;justify-content:flex-end">
      <button class="ghost" type="button" data-action="closeModal">Cancel</button>
      <button class="primary" id="confirmDeletePersonBtn" style="background:var(--danger,#9c3541);border-color:var(--danger,#9c3541)" type="button">Remove person</button>
    </div>
  `);
  const btn = $('#confirmDeletePersonBtn');
  if (btn) {
    btn.onclick = async () => {
      try {
        await busy(btn, async () => {
          await post(`/api/person/${pid}/delete`);
          closeModal();
          toast(`Removed ${name}`);
          await refreshPeople();
          if (state.currentView === 'person' && Number(state.currentPerson) === pid) {
            route('people');
          } else if (state.currentView === 'people') {
            peoplePage();
          } else if (state.currentView === 'home') {
            route('home');
          }
        }, 'Removing…');
      } catch (e) {
        err(e);
      }
    };
  }
}

async function deleteRelationshipModal(relId, description) {
  const rid = Number(relId);
  const desc = description || 'this relationship';
  if (!confirm(`Are you sure you want to remove the relationship: "${desc}"?`)) return;
  try {
    await post(`/api/relationship/${rid}/delete`);
    toast('Relationship removed');
    if (state.currentView === 'people') {
      peoplePage();
    }
  } catch (e) {
    err(e);
  }
}

async function tasks(){const as=await api('/api/actions');state.tasks=as;$('#main').innerHTML=`<div class="page-head"><div><div class="eyebrow">Coordination</div><h1>Current attention</h1><p>Only concrete next steps that still need attention appear here. Low-signal, conditional, stale, or duplicate extracted recommendations stay preserved quietly in history.</p></div><button class="primary" data-action="newTask">＋ New task</button></div><div class="toolbar task-filters" id="taskFilters">${[['current','Current'],['overdue','Overdue'],['week','Due this week'],['results','With results']].map(x=>`<button class="filter-chip ${state.taskFilter===x[0]?'active':''}" data-f="${x[0]}">${x[1]}</button>`).join('')}<select id="taskPersonFilter"><option value="">All people</option>${state.people.map(p=>`<option value="${p.id}">${esc(p.name)}</option>`).join('')}</select><select id="taskTypeFilter"><option value="">All types</option>${['task','test','appointment','followup','medication','document','other'].map(x=>`<option value="${x}">${x}</option>`).join('')}</select></div><div id="taskGroups"></div><div id="taskArchive"></div>`;bindTaskFilters();renderTaskList()}
function bindTaskFilters(){$$('#taskFilters [data-f]').forEach(b=>b.onclick=()=>{state.taskFilter=b.dataset.f;$$('#taskFilters [data-f]').forEach(x=>x.classList.toggle('active',x===b));renderTaskList()});$('#taskPersonFilter').onchange=renderTaskList;$('#taskTypeFilter').onchange=renderTaskList}
function renderTaskList(){const box=$('#taskGroups');if(!box)return;const f=state.taskFilter||'current',pid=Number($('#taskPersonFilter')?.value)||null,type=$('#taskTypeFilter')?.value||null;const today=new Date();today.setHours(0,0,0,0);const in7=new Date(today);in7.setDate(in7.getDate()+7);const list=(state.tasks||[]).filter(a=>{if(!isAttentionAction(a))return false;if(pid!=null&&a.person_id!==pid)return false;if(type&&a.action_type!==type)return false;if(f==='overdue')return !!a.due_date&&new Date(a.due_date+'T00:00:00')<today;if(f==='week'){const d=a.due_date?new Date(a.due_date+'T00:00:00'):null;return !!d&&d>=today&&d<=in7}if(f==='results')return hasResult(a);return true});const groups={};list.forEach(a=>{const k=a.person_id||0;(groups[k]=groups[k]||{name:a.person_name||'Family / unassigned',items:[]}).items.push(a)});const ordered=Object.values(groups).sort((x,y)=>x.name.localeCompare(y.name));box.innerHTML=ordered.map(g=>`<div class="section"><div class="section-head task-group-head"><h2>${esc(g.name)}</h2><span class="small muted">${g.items.length} current</span></div><div class="card">${g.items.map(actionHTML).join('')}</div></div>`).join('')||'<div class="empty">Nothing currently needs attention in this view.</div>';const background=(state.tasks||[]).filter(a=>isOpenAction(a)&&!isAttentionAction(a));const arch=(state.tasks||[]).filter(a=>!isOpenAction(a));let extra='';if(background.length)extra+=`<details class="card" style="margin-top:14px"><summary><b>Quiet background (${background.length})</b> <span class="small muted">preserved, not current attention</span></summary><div class="notice" style="margin-top:10px">These recommendations were not deleted or marked complete. They are simply excluded from the active queue because they are conditional, low-signal, undated/stale, or otherwise lack a concrete current obligation.</div><div style="margin-top:10px">${background.map(actionHTML).join('')}</div></details>`;if(arch.length)extra+=`<details class="card" style="margin-top:14px"><summary><b>Completed / archived (${arch.length})</b></summary><div style="margin-top:10px">${arch.map(actionHTML).join('')}</div></details>`;$('#taskArchive').innerHTML=extra}
function taskFormHTML(a={}){const selected=(v,x)=>String(v||'')===x?'selected':'';return `<form id="taskEditForm"><label><span class="field-label">Person</span><select name="person_id"><option value="">Family / unassigned</option>${personOptions(a.person_id||'')}</select></label><label><span class="field-label">Task</span><input name="title" required value="${esc(a.title||'')}"></label><div class="form-grid"><label><span class="field-label">Type</span><select name="action_type">${['task','test','appointment','followup','medication','document','other'].map(x=>`<option value="${x}" ${selected(a.action_type||'task',x)}>${x.replaceAll('_',' ')}</option>`).join('')}</select></label><label><span class="field-label">Priority</span><select name="priority">${['low','normal','high'].map(x=>`<option value="${x}" ${selected(a.priority||'normal',x)}>${x}</option>`).join('')}</select></label><label><span class="field-label">Due date</span><input name="due_date" type="date" value="${esc(a.due_date||'')}"></label><label><span class="field-label">Recommended on</span><input name="order_date" type="date" value="${esc(a.order_date||'')}"></label><label><span class="field-label">Responsible person</span><input name="responsible_person" value="${esc(a.responsible_person||'')}" placeholder="Optional name or role"></label></div><label><span class="field-label">Why this action exists</span><textarea name="reason" placeholder="Clinical recommendation, document follow-up, personal plan…">${esc(a.reason||'')}</textarea></label><label><span class="field-label">Recurrence / timing rule</span><input name="recurrence" value="${esc(a.recurrence||'')}" placeholder="Optional, e.g. after repeat TVS"></label><label><span class="field-label">Notes</span><textarea name="notes">${esc(a.notes||'')}</textarea></label><button class="primary">Save task</button></form>`}
function bindTaskForm(form,save){form.onsubmit=async e=>{e.preventDefault();const button=form.querySelector('button[type=submit],button.primary');try{await busy(button,()=>save(Object.fromEntries(new FormData(form).entries())),'Saving…')}catch(x){err(x)}}}
function newTask(pid=''){modal('New task',taskFormHTML({person_id:pid,action_type:'task',priority:'normal'}));bindTaskForm($('#taskEditForm'),async payload=>{await post('/api/action',payload);closeModal();toast('Task saved');route('tasks')})}
const CURRENT_MEDICATION_STATUSES=new Set(['active','needs_confirmation','on_hold']);
function isCurrentMedication(m){return CURRENT_MEDICATION_STATUSES.has(String(m.status||'').trim().toLowerCase())}
function medicationHistoryHTML(ms){if(!ms.length)return '';return `<details class="medication-history-drawer"><summary><span class="medication-history-title"><b>Medication history</b><span class="small muted">completed, discontinued, or historical · ${ms.length} medication${ms.length===1?'':'s'}</span></span><span class="medication-history-toggle">Show history</span></summary><div class="medication-history-body">${medTable(ms,true)}</div></details>`}
async function person(id,tab='overview'){state.currentPersonTab=tab;const d=await api('/api/person/'+id),p=d.person;state.currentPerson=id;state.currentPersonData=d;setNav('person',id);$('#main').innerHTML=`<div class="page-head person-page-head"><div><div class="eyebrow">${esc(p.relation)}</div><h1>${esc(p.name)}</h1><p>${esc(p.overview||'Longitudinal family health record')}</p></div><div class="toolbar"><a class="btn" href="/api/ai_packet/${id}">Export handoff</a><button class="secondary" ${actionAttrs('openAIForPerson',[id], 'click')}>✦ Ask about ${esc(p.name)}</button><button class="secondary" ${actionAttrs('newTask',[id], 'click')}>＋ Task</button><button class="ghost danger-text" ${actionAttrs('deletePersonModal',[id,p.name], 'click')} title="Remove ${esc(p.name)}">Remove person</button></div></div>${p.notes?`<div class="notice warn"><b>Archive note:</b> ${esc(p.notes)}</div>`:''}<div class="tabs">${[['overview','Overview'],['timeline','Timeline'],['meds','Medications'],['tests','Tests'],['docs','Documents'],['visits','Visits']].map(x=>`<button class="${tab===x[0]?'active':''}" ${actionAttrs('person',[id,x[0]], 'click')}>${x[1]}</button>`).join('')}</div><div id="personTab"></div>`;let html='';if(tab==='overview')html=`<div class="overview-columns"><div class="overview-column overview-column-left"><section class="card problem-card overview-card"><h2>Problem list</h2><div class="clinical-list">${d.conditions.map(c=>`<div class="clinical-item"><div class="clinical-item-main"><div class="clinical-title"><b>${esc(c.name)}</b> ${badge(c.status)}</div>${c.notes?`<div class="small muted clinical-note">${esc(c.notes)}</div>`:''}<div class="clinical-meta">${badge(c.verification)}</div></div><div class="clinical-item-actions row-actions"><button class="ghost smallbtn" ${actionAttrs('editCanonicalModal',["condition",c.id,c], 'click')}>Edit</button><button class="ghost smallbtn" ${actionAttrs('viewRevisionsModal',['condition',c.id,c.name], 'click')}>History</button><button class="ghost smallbtn danger-text" ${actionAttrs('deleteCanonicalModal',['condition',c.id,c.name], 'click')}>Delete</button></div></div>`).join('')||'<div class="empty">No structured conditions.</div>'}</div></section><section class="overview-panel overview-medicines"><div class="section-head"><h2>Current / uncertain medicines</h2>${d.medications.some(isCurrentMedication)?'<button class="ghost smallbtn" data-action="openMedicationCourseModal">Update course</button>':''}</div>${medTable(d.medications.filter(isCurrentMedication).slice(0,10),false,true)}</section></div><div class="overview-column overview-column-right"><section class="card attention-card overview-card"><h2>Current attention</h2>${d.actions.filter(isAttentionAction).map(a=>actionHTML({...a,person_name:p.name})).join('')||'<div class="empty">No open tasks.</div>'}</section><section class="overview-panel overview-tests"><div class="section-head"><h2>Recent tests</h2></div>${testTable(d.tests.slice(0,10),true)}</section></div></div>`;if(tab==='timeline')html=timeline(d.timeline);if(tab==='meds'){const currentMedications=d.medications.filter(isCurrentMedication),historicalMedications=d.medications.filter(m=>!isCurrentMedication(m)),currentCount=currentMedications.length;html=`<div class="notice warn">Medication status is an organizer field, not a treatment instruction. Verify unclear brands/doses against the original or a clinician/pharmacist.</div><div class="section-head medication-section-head"><div><h2>Current medications</h2><p>${currentCount?`${currentCount} active or unresolved medication${currentCount===1?'':'s'} shown here. Completed and historical courses are kept below for reference.`:'No active or unresolved medications recorded.'}</p></div>${currentCount?`<button class="primary" data-action="openMedicationCourseModal">✓ Update medication course</button>`:''}</div>${medTable(currentMedications,true)}${medicationHistoryHTML(historicalMedications)}`;}if(tab==='tests')html=testTable(d.tests);if(tab==='docs')html=`<div class="card document-list-card">${d.documents.map(x=>docRow({...x,primary_person:p.name})).join('')||'<div class="empty">No documents.</div>'}</div>`;if(tab==='visits')html=d.visits.map(v=>`<article class="card visit-card"><div class="visit-card-head"><div class="visit-card-main"><div class="small muted">${fmt(v.visit_date)} · ${esc(v.doctor||'doctor not recorded')} · ${esc(v.specialty||'')}</div><h3>${esc(v.reason||'Visit')}</h3></div><div class="row-actions visit-card-actions"><button class="ghost smallbtn" ${actionAttrs('editCanonicalModal',["visit",v.id,v], 'click')}>Edit</button><button class="ghost smallbtn" ${actionAttrs('viewRevisionsModal',['visit',v.id,v.reason||'Visit'], 'click')}>History</button><button class="ghost smallbtn danger-text" ${actionAttrs('deleteCanonicalModal',['visit',v.id,v.reason||'Visit'], 'click')}>Delete</button></div></div>${v.findings?`<p><b>Findings:</b> ${esc(v.findings)}</p>`:''}${v.plan?`<p><b>Plan:</b> ${esc(v.plan)}</p>`:''}<div class="visit-card-meta">${badge(v.verification)}</div></article>`).join('')||'<div class="empty">No structured visits.</div>';$('#personTab').innerHTML=html}

function timeline(items){return `<div class="timeline">${items.map(t=>`<div class="event"><div class="event-date">${fmt(t.event_date)} · ${esc(t.event_type)}</div><h4>${esc(t.title)} ${badge(t.verification)}</h4><p>${esc(t.summary||'')}</p><div class="event-actions row-actions">${t.source_document_id?`<button class="ghost smallbtn" ${actionAttrs('openDocument',[t.source_document_id], 'click')}>Open source</button>`:''}<button class="ghost smallbtn" ${actionAttrs('editCanonicalModal',["timeline",t.id,t], 'click')}>Edit</button><button class="ghost smallbtn" ${actionAttrs('viewRevisionsModal',['timeline',t.id,t.title], 'click')}>History</button><button class="ghost smallbtn danger-text" ${actionAttrs('deleteCanonicalModal',['timeline',t.id,t.title], 'click')}>Delete</button></div></div>`).join('')||'<div class="empty">No timeline events.</div>'}</div>`}

function medTable(ms,all=false,compact=false){
  if(!ms.length)return '<div class="empty">No structured medications.</div>';
  return `<div class="record-stack medication-record-stack ${compact?'compact-record-stack':''}">${ms.map(m=>{
    const started=[fmt(m.start_date),m.duration?esc(m.duration):''].filter(Boolean).join(' · ')||'Not recorded';
    return `<article class="record-card medication-record">
      <div class="record-card-head">
        <div class="record-card-heading">
          <div class="record-kicker">Medication</div>
          <h3>${esc(m.name)}${m.strength?` <span class="record-title-muted">${esc(m.strength)}</span>`:''}</h3>
        </div>
        <div class="record-badges">${badge(m.status)} ${badge(m.verification)}</div>
      </div>
      <div class="record-fields">
        <div class="record-field"><span class="record-label">Schedule</span><div class="record-value">${esc(m.schedule||'Unknown')}</div></div>
        <div class="record-field"><span class="record-label">Dates / duration</span><div class="record-value">${started}</div></div>
        ${m.reason?`<div class="record-field record-field-wide"><span class="record-label">Reason / context</span><div class="record-value record-long-text">${esc(m.reason)}</div></div>`:''}
      </div>
      <div class="record-card-footer">
        <div class="record-source-group">${m.source_document_id?`<button class="ghost smallbtn" ${actionAttrs('openDocument',[m.source_document_id], 'click')}>Source</button>`:'<span class="small muted">No linked source</span>'}</div>
        <div class="record-actions">${all&&['active','needs_confirmation','on_hold','historical_order'].includes(m.status)?`<button class="secondary smallbtn" ${actionAttrs('openMedicationCourseModal',[m.id], 'click')}>✓ Finish / update course</button>`:''}<button class="ghost smallbtn" ${actionAttrs('editCanonicalModal',["medication",m.id,m], 'click')}>Edit</button><button class="ghost smallbtn" ${actionAttrs('viewRevisionsModal',['medication',m.id,m.name], 'click')}>History</button><button class="ghost smallbtn danger-text" ${actionAttrs('deleteCanonicalModal',['medication',m.id,m.name], 'click')}>Delete</button>${all?`<select class="table-select" aria-label="Medication status" ${actionAttrs('setMed',[m.id], 'change')}><option value="">Other status…</option>${lifecycleOptions('medication',m.status)}</select>`:''}</div>
      </div>
    </article>`}).join('')}</div>`
}

function medicationCourseKey(m){
  const duration=String(m.duration||'').trim().toLowerCase().replace(/\s+/g,' ');
  const started=String(m.start_date||'').trim();
  const prescriber=String(m.prescriber||'').trim().toLowerCase();
  if(m.source_document_id)return `doc:${m.source_document_id}|start:${started}|duration:${duration||'?'}`;
  if(started||prescriber||duration)return `course:${started}|${prescriber}|${duration||'?'}`;
  return `med:${m.id}`;
}
function medicationCourseGroups(ms){
  const groups=new Map();
  ms.forEach(m=>{const key=medicationCourseKey(m);if(!groups.has(key))groups.set(key,[]);groups.get(key).push(m)});
  return [...groups.entries()].map(([key,items])=>({key,items}));
}
function medicationGroupLabel(items){
  const first=items[0]||{};
  const bits=[];
  if(first.source_document_id)bits.push(`DOC-${first.source_document_id}`);
  if(first.start_date)bits.push(`started ${fmt(first.start_date)}`);
  if(first.duration)bits.push(esc(first.duration));
  if(first.prescriber)bits.push(esc(first.prescriber));
  return bits.join(' · ')||'Unlinked medication course';
}
function ensureMedicationCoursePickerStyles(){
  // Critical picker layout travels with the JavaScript on purpose. The main
  // stylesheet still contains the same rules, but this prevents a stale or
  // partially cached CSS bundle from ever turning medication rows into blank
  // separator lines on an update surface.
  if(document.getElementById('medCourseRuntimeStylesV3'))return;
  const style=document.createElement('style');
  style.id='medCourseRuntimeStylesV3';
  style.textContent=`
    .med-course-modal{width:min(860px,calc(100vw - 24px))!important;max-height:90vh!important;overflow:auto!important}
    .med-course-modal-body{padding:0!important;overflow:visible!important}
    .med-course-form{display:block!important;height:auto!important;min-height:0!important}
    .med-course-intro{padding:18px 20px 8px!important;background:#fff!important}
    .med-course-list{display:block!important;height:auto!important;min-height:0!important;max-height:none!important;overflow:visible!important;padding:4px 20px 8px!important;background:#fff!important}
    .med-course-group{display:block!important;margin:0 0 12px!important;padding:0!important;border:1px solid var(--line)!important;border-radius:12px!important;background:#fff!important;overflow:hidden!important;box-shadow:none!important}
    .med-course-group-head{display:flex!important;align-items:center!important;justify-content:space-between!important;gap:12px!important;padding:11px 13px!important;background:#f6f9f8!important;border-bottom:1px solid var(--line)!important;color:var(--ink)!important}
    .med-course-group-copy{display:block!important;min-width:0!important}
    .med-course-group-copy>b{display:block!important;color:var(--ink)!important;font-size:13px!important;line-height:1.35!important;opacity:1!important;visibility:visible!important;white-space:normal!important}
    .med-course-group-copy>span{display:block!important;margin-top:2px!important;color:var(--muted)!important;font-size:11px!important;line-height:1.4!important;opacity:1!important;visibility:visible!important;white-space:normal!important}
    .med-course-items{display:block!important;background:#fff!important}
    .med-course-row{display:grid!important;grid-template-columns:22px minmax(0,1fr)!important;align-items:start!important;gap:10px!important;width:100%!important;min-height:52px!important;margin:0!important;padding:12px 13px!important;border:0!important;border-top:1px solid #edf1f2!important;border-radius:0!important;background:#fff!important;color:var(--ink)!important;cursor:pointer!important;box-sizing:border-box!important;opacity:1!important;visibility:visible!important}
    .med-course-row:first-child{border-top:0!important}
    .med-course-row:hover{background:#f8fbfa!important}
    .med-course-row.selected{background:#f0f8f5!important;box-shadow:inset 3px 0 0 var(--accent)!important}
    .med-course-input{appearance:auto!important;-webkit-appearance:checkbox!important;display:block!important;width:18px!important;min-width:18px!important;max-width:18px!important;height:18px!important;min-height:18px!important;margin:2px 0 0!important;padding:0!important;border-radius:3px!important;box-shadow:none!important;accent-color:var(--accent)!important}
    .med-course-copy{display:block!important;min-width:0!important;color:var(--ink)!important;opacity:1!important;visibility:visible!important}
    .med-course-copy>b{display:block!important;color:var(--ink)!important;font-size:13px!important;line-height:1.35!important;font-weight:700!important;opacity:1!important;visibility:visible!important;white-space:normal!important;overflow-wrap:anywhere!important}
    .med-course-copy>span{display:block!important;margin-top:2px!important;color:var(--muted)!important;font-size:11px!important;line-height:1.45!important;opacity:1!important;visibility:visible!important;white-space:normal!important;overflow-wrap:anywhere!important}
    .med-course-controls{display:block!important;padding:14px 20px 18px!important;border-top:1px solid var(--line)!important;background:#fff!important;box-shadow:none!important}
    .med-course-footer-row{display:flex!important;align-items:center!important;justify-content:space-between!important;gap:12px!important;margin-top:10px!important}
    .med-course-summary{display:block!important;min-width:0!important;flex:1 1 auto!important;padding:9px 11px!important;border-radius:10px!important;background:#f5f8f7!important;color:var(--muted)!important;font-size:11px!important;line-height:1.45!important}
    .med-course-group[hidden],.med-course-row[hidden]{display:none!important}
    @media(max-width:720px){
      .med-course-modal{width:calc(100vw - 12px)!important;max-height:calc(100vh - 12px)!important}
      .med-course-intro{padding:14px 14px 6px!important}
      .med-course-list{padding:4px 14px 6px!important}
      .med-course-controls{padding:12px 14px 14px!important}
      .med-course-group-head{align-items:flex-start!important;flex-direction:column!important}
      .med-course-footer-row{align-items:stretch!important;flex-direction:column!important}
      .med-course-footer-row>button{width:100%!important}
    }
  `;
  document.head.appendChild(style);
}

async function openMedicationCourseModal(seedId=null,preferredStatus='completed'){
  const pid=Number(state.currentPerson||state.currentPersonData?.person?.id||0);
  if(!pid){toast('Open a patient record first');return}

  ensureMedicationCoursePickerStyles();

  // Mutation surfaces always refresh their source records before rendering.
  // This prevents an older patient snapshot from deciding which medications
  // can be completed, stopped, or put on hold.
  modal('Update medication course','<div class="loading">Loading current medication courses…</div>');
  let fresh;
  try{
    fresh=await api(`/api/person/${pid}?_=${Date.now()}`);
    state.currentPersonData=fresh;
  }catch(e){closeModal();err(e);return}

  const all=Array.isArray(fresh?.medications)?fresh.medications:[];
  const eligible=all.filter(m=>['active','needs_confirmation','on_hold','historical_order'].includes(String(m.status||'')));
  if(!eligible.length){
    modal('Update medication course','<div class="empty"><b>No medication course needs an outcome update.</b><div class="small muted">There are no active, on-hold, historical-order, or confirmation-needed medication records for this patient.</div></div>');
    return;
  }

  const seed=seedId==null?null:eligible.find(m=>Number(m.id)===Number(seedId));
  const seedKey=seed?medicationCourseKey(seed):null;
  const groups=medicationCourseGroups(eligible);
  const singleGroup=groups.length===1;
  const selectedInitially=new Set();

  groups.forEach(g=>{
    const autoGroup=seedKey===g.key||(!seed&&singleGroup);
    const hasCourseContext=g.items.some(m=>m.duration||m.source_document_id||m.start_date);
    if(autoGroup&&hasCourseContext)g.items.forEach(m=>selectedInitially.add(Number(m.id)));
  });
  if(seed)selectedInitially.add(Number(seed.id));

  const groupHtml=groups.map((g,gi)=>{
    const rows=g.items.map(m=>{
      const checked=selectedInitially.has(Number(m.id));
      const name=(m.name||'').trim()||`Medication MED-${m.id}`;
      const details=[m.strength,m.schedule,m.duration,String(m.status||'').replaceAll('_',' ')].filter(Boolean).map(esc).join(' · ');
      const source=m.source_document_id?`DOC-${m.source_document_id}`:'';
      return `<label class="med-course-row ${checked?'selected':''}" data-med-row data-course="${gi}" data-med-id="${m.id}"><input class="med-course-input" type="checkbox" value="${m.id}" ${checked?'checked':''} aria-label="Select ${esc(name)}"><span class="med-course-copy"><b>${esc(name)}</b><span>${details||'Medication details not recorded'}${source?` · ${esc(source)}`:''}</span></span></label>`;
    }).join('');
    const selectedCount=g.items.filter(m=>selectedInitially.has(Number(m.id))).length;
    return `<section class="med-course-group" data-course-group="${gi}"><div class="med-course-group-head"><div class="med-course-group-copy"><b>${medicationGroupLabel(g.items)}</b><span>${g.items.length} medication${g.items.length===1?'':'s'} in this course group</span></div><button type="button" class="ghost smallbtn med-course-group-toggle" data-course="${gi}">${selectedCount===g.items.length?'Clear group':'Select group'}</button></div><div class="med-course-items">${rows}</div></section>`;
  }).join('');

  modal('Update medication course',`<form id="medCourseForm" class="med-course-form"><div class="med-course-intro"><div class="notice"><b>One outcome, one date, one approval.</b><div class="small">Select every medication that reached the same outcome. Each medication keeps its own history and source record.</div></div>${eligible.length>8?'<label class="med-course-filter"><span class="field-label">Find medication</span><input id="medCourseFilter" type="search" autocomplete="off" placeholder="Filter by medication, schedule, duration, or source…"></label>':''}</div><div class="med-course-list" id="medCourseList">${groupHtml}</div><div class="med-course-controls"><div class="form-grid med-course-outcome-grid"><label><span class="field-label">Outcome</span><select name="status" id="medCourseStatus"><option value="completed" ${preferredStatus==='completed'?'selected':''}>Completed as planned</option><option value="discontinued" ${preferredStatus==='discontinued'?'selected':''}>Stopped early / discontinued</option><option value="on_hold" ${preferredStatus==='on_hold'?'selected':''}>Placed on hold</option></select></label><label id="medCourseDateWrap"><span class="field-label">Effective date</span><input type="date" name="event_date" value="${localISODate()}"></label></div><label id="medCourseReasonWrap" hidden><span class="field-label" id="medCourseReasonLabel">Shared reason</span><textarea name="reason" placeholder="One note applies to every selected medication."></textarea><div class="hint">You only enter this once. Existing medication notes are preserved.</div></label><div class="med-course-footer-row"><div class="med-course-summary" id="medCourseSummary"></div><button class="primary" type="submit">Apply to selected medications</button></div></div></form>`);

  const modalEl=$('#modalRoot .modal');
  if(modalEl)modalEl.classList.add('med-course-modal');
  const body=$('#modalRoot .modal-body');
  if(body)body.classList.add('med-course-modal-body');

  const form=$('#medCourseForm'),status=$('#medCourseStatus'),dateWrap=$('#medCourseDateWrap'),reasonWrap=$('#medCourseReasonWrap'),reasonLabel=$('#medCourseReasonLabel'),summary=$('#medCourseSummary');
  const inputs=()=>[...form.querySelectorAll('.med-course-input')];
  const selectedIds=()=>inputs().filter(i=>i.checked).map(i=>Number(i.value));
  const syncRow=(input)=>{const row=input.closest('.med-course-row');if(row)row.classList.toggle('selected',input.checked)};
  const visibleInputsForGroup=(course)=>inputs().filter(i=>i.closest('.med-course-row')?.dataset.course===String(course)&&!i.closest('.med-course-row')?.hidden);
  const syncGroupButtons=()=>form.querySelectorAll('.med-course-group-toggle').forEach(g=>{const members=visibleInputsForGroup(g.dataset.course);g.textContent=members.length&&members.every(i=>i.checked)?'Clear group':'Select group'});
  const syncSummary=()=>{const n=selectedIds().length;summary.innerHTML=n?`<b>${n}</b> of ${eligible.length} medication${eligible.length===1?'':'s'} selected · ${status.value==='completed'?'No separate reason is required for normal course completion.':'One shared reason can cover the whole selection.'}`:'<span class="danger-text">Select at least one medication.</span>';syncGroupButtons()};

  inputs().forEach(input=>{syncRow(input);input.onchange=()=>{syncRow(input);syncSummary()}});
  form.querySelectorAll('.med-course-group-toggle').forEach(g=>g.onclick=()=>{const members=visibleInputsForGroup(g.dataset.course);const makeSelected=members.length&&!members.every(i=>i.checked);members.forEach(i=>{i.checked=makeSelected;syncRow(i)});syncSummary()});

  const filter=$('#medCourseFilter');
  if(filter)filter.oninput=()=>{
    const q=filter.value.trim().toLowerCase();
    form.querySelectorAll('.med-course-group').forEach(group=>{
      let visible=0;
      group.querySelectorAll('.med-course-row').forEach(row=>{const show=!q||row.textContent.toLowerCase().includes(q);row.hidden=!show;if(show)visible++});
      group.hidden=!visible;
    });
    syncGroupButtons();
  };

  const syncOutcome=()=>{const v=status.value;reasonWrap.hidden=v==='completed';dateWrap.hidden=v==='on_hold';reasonLabel.textContent=v==='discontinued'?'Why was this course stopped? (optional)':'Why was it placed on hold? (optional)';syncSummary()};
  status.onchange=syncOutcome;syncOutcome();

  form.onsubmit=async e=>{e.preventDefault();const selected=selectedIds();if(!selected.length){syncSummary();return}const btn=form.querySelector('button[type=submit]');try{await busy(btn,async()=>{const fd=Object.fromEntries(new FormData(form).entries());const result=await post('/api/medications/bulk-lifecycle',{medication_ids:selected,status:status.value,event_date:status.value==='on_hold'?null:fd.event_date||null,reason:fd.reason||''});closeModal();toast(`${result.count||selected.length} medication${(result.count||selected.length)===1?'':'s'} updated`);await person(state.currentPerson,'meds')},'Updating course…')}catch(x){err(x)}};
}

async function setMed(id,status,selectEl=null){
  if(!status)return;
  if(['completed','discontinued','on_hold'].includes(status)){if(selectEl)selectEl.value='';openMedicationCourseModal(id,status);return}
  try{await post(`/api/medication/${id}/status`,{status});toast('Medication status updated');person(state.currentPerson,'meds')}catch(e){if(selectEl)selectEl.value='';err(e)}
}
function testSourceButtons(t){const refs=[];if(t.order_source_document_id)refs.push(`<button class="ghost smallbtn" ${actionAttrs('openDocument',[t.order_source_document_id], 'click')}>Order</button>`);if(t.result_source_document_id&&t.result_source_document_id!==t.order_source_document_id)refs.push(`<button class="ghost smallbtn" ${actionAttrs('openDocument',[t.result_source_document_id], 'click')}>Result</button>`);if(!refs.length&&t.source_document_id)refs.push(`<button class="ghost smallbtn" ${actionAttrs('openDocument',[t.source_document_id], 'click')}>Open</button>`);return refs.length?`<div>${refs.join(' ')}</div>`:''}
function testTable(ts,compact=false){
  if(!ts.length)return '<div class="empty">No structured tests.</div>';
  return `<div class="record-stack test-record-stack ${compact?'compact-record-stack':''}">${ts.map(t=>{
    const measured=[t.result_value,t.unit].filter(Boolean).join(' ');
    const result=measured||t.result_text||(t.status==='completed'?'See report':'Awaiting result');
    const longCompact=compact&&String(result).length>260;
    const resultHTML=longCompact
      ? `<details class="record-disclosure"><summary><span class="record-result-preview">${esc(String(result).slice(0,210))}…</span><span class="record-disclosure-action">View full result</span></summary><div class="record-result-full">${esc(result)}</div></details>`
      : `<div class="record-value record-long-text">${esc(result)}</div>`;
    return `<article class="record-card test-record">
      <div class="record-card-head">
        <div class="record-card-heading">
          <div class="record-kicker">${fmt(t.test_date||t.ordered_date)||'Date not recorded'}</div>
          <h3>${esc(t.name)}</h3>
        </div>
        <div class="record-badges">${badge(t.status)} ${badge(t.verification)}</div>
      </div>
      <div class="record-fields">
        <div class="record-field record-field-wide record-result-field"><span class="record-label">Result / interpretation</span>${resultHTML}</div>
      </div>
      <div class="record-card-footer">
        <div class="record-source-group">${testSourceButtons(t)||'<span class="small muted">No linked source</span>'}</div>
        <div class="record-actions"><button class="ghost smallbtn" ${actionAttrs('editCanonicalModal',["test",t.id,t], 'click')}>Edit</button><button class="ghost smallbtn" ${actionAttrs('viewRevisionsModal',['test',t.id,t.name], 'click')}>History</button><button class="ghost smallbtn danger-text" ${actionAttrs('deleteCanonicalModal',['test',t.id,t.name], 'click')}>Delete</button>${!['completed'].includes(t.status)?`<select class="table-select" aria-label="Test lifecycle" ${actionAttrs('setTest',[t.id], 'change')}><option value="">Lifecycle…</option>${lifecycleOptions('test',t.status)}</select>`:''}</div>
      </div>
    </article>`}).join('')}</div>`
}

async function setTest(id,status){if(!status)return;try{await post(`/api/test/${id}/status`,{status,event_date:localISODate()});toast('Investigation lifecycle updated');person(state.currentPerson,'tests')}catch(e){err(e)}}
async function peoplePage(){
  const rels = await api('/api/relationships');
  await refreshPeople();
  $('#main').innerHTML = `
    <div class="page-head">
      <div>
        <div class="eyebrow">Family graph</div>
        <h1>People & relationships</h1>
        <p>Biological relationships are stored explicitly so Family Health Hub can compare first-degree relatives without guessing family structure.</p>
      </div>
    </div>
    <div class="section" style="margin-top:0;margin-bottom:24px">
      <div class="section-head">
        <h2>Family members (${state.people.length})</h2>
      </div>
      <div class="grid grid-3 people-grid">
        ${state.people.map(p=>`
          <div class="card person-card" style="cursor:default">
            <div style="display:flex;justify-content:space-between;align-items:flex-start">
              <div class="relation">${esc(p.relation)}</div>
              <button class="ghost smallbtn danger-text" ${actionAttrs('deletePersonModal',[p.id,p.name], 'click')} title="Remove ${esc(p.name)}" style="padding:2px 6px">Remove</button>
            </div>
            <h3 style="margin-top:4px">${esc(p.name)}</h3>
            <div class="small muted" style="min-height:36px">${esc(p.overview||'No overview recorded.')}</div>
            <div class="mini-row" style="align-items:center;justify-content:space-between;margin-top:12px">
              <span>${p.sex?esc(p.sex):'Sex unrecorded'} · ${p.date_of_birth?esc(p.date_of_birth):(p.approx_age?`Age ~${esc(p.approx_age)}`:'Age unrecorded')}</span>
              <button class="secondary smallbtn" ${actionAttrs('route',['person',p.id], 'click')}>Open profile →</button>
            </div>
          </div>
        `).join('')||'<div class="empty">No family members yet. Add your first member below.</div>'}
      </div>
    </div>
    <div class="grid grid-2 people-form-grid">
      <div class="form-card">
        <h2>Add person</h2>
        <form id="personForm">
          <div class="form-grid">
            <label><span class="field-label">Name</span><input name="name" required></label>
            <label><span class="field-label">Relationship label</span><input name="relation" placeholder="Self, Father, Mother…" required></label>
          </div>
          <div class="form-grid">
            <label><span class="field-label">Sex (optional)</span>
              <select name="sex">
                <option value="">Unknown / not recorded</option>
                <option>Male</option>
                <option>Female</option>
                <option>Other</option>
              </select>
            </label>
            <label><span class="field-label">Date of birth</span><input name="date_of_birth" type="date"></label>
          </div>
          <label><span class="field-label">Overview</span><textarea name="overview"></textarea></label>
          <button class="primary">Add person</button>
        </form>
      </div>
      <div class="form-card">
        <h2>Add relationship</h2>
        <form id="relForm">
          <div class="form-grid">
            <label><span class="field-label">Person A</span><select name="person_a_id">${personOptions()}</select></label>
            <label><span class="field-label">Person B</span><select name="person_b_id">${personOptions()}</select></label>
          </div>
          <div class="form-grid">
            <label><span class="field-label">A is B's… / relationship</span><input name="relationship_type" placeholder="biological father, sibling…" required></label>
            <label><span class="field-label">Biological relationship?</span>
              <select name="biological">
                <option value="unknown">Unknown / not applicable</option>
                <option value="1">Yes</option>
                <option value="0">No</option>
              </select>
            </label>
          </div>
          <button class="primary">Save relationship</button>
        </form>
      </div>
    </div>
    <div class="section">
      <h2>Saved relationships</h2>
      <div class="card">
        ${rels.map(r=>`
          <div class="doc-row">
            <div class="doc-icon">↔</div>
            <div>
              <b>${esc(r.person_a)}</b> → ${esc(r.relationship_type)} → <b>${esc(r.person_b)}</b>
              <div class="small muted">biological: ${r.biological==null?'unknown':r.biological?'yes':'no'} · ${esc(r.certainty)}</div>
            </div>
            <div class="doc-actions">
              <button class="ghost smallbtn danger-text" ${actionAttrs('deleteRelationshipModal',[r.id,`${r.person_a} → ${r.relationship_type} → ${r.person_b}`], 'click')} title="Remove relationship">✕</button>
            </div>
          </div>
        `).join('')||'<div class="empty">No explicit relationships yet.</div>'}
      </div>
    </div>
  `;
  $('#personForm').onsubmit = async e => {
    e.preventDefault();
    try {
      await post('/api/person', Object.fromEntries(new FormData(e.target).entries()));
      toast('Person added');
      await refreshPeople();
      peoplePage();
    } catch (x) { err(x); }
  };
  $('#relForm').onsubmit = async e => {
    e.preventDefault();
    try {
      await post('/api/relationship', Object.fromEntries(new FormData(e.target).entries()));
      toast('Relationship saved');
      peoplePage();
    } catch (x) { err(x); }
  };
}
function selectOnlyPerson(id){$$('.ai-person').forEach(c=>c.checked=Number(c.value)===Number(id))}
function aiSessionListHTML(){return (state.aiSessions||[]).length?state.aiSessions.map(s=>`<button class="ai-session-item ${Number(state.currentAISession)===Number(s.id)?'active':''}" ${actionAttrs('openAISession',[s.id], 'click')}><b>${esc(s.title)}</b><span>${s.message_count||0} messages · ${esc((s.last_message_at||s.updated_at||'').replace('T',' ').slice(0,16))}</span></button>`).join(''):'<div class="small muted" style="padding:8px 2px">No investigations yet.</div>'}
function renderMarkdown(src){if(!src)return '';try{let text=String(src).replace(/\r\n/g,'\n');text=text.replace(/\$([^$]+)\$/g,(_,math)=>math.replace(/\\times/g,'×').replace(/\\rightarrow/g,'→').replace(/\\leftarrow/g,'←').replace(/\\text\{([^}]+)\}/g,'$1').replace(/\\mu/g,'µ').replace(/\\ge/g,'≥').replace(/\\le/g,'≤').replace(/\\pm/g,'±').replace(/\\--/g,'–'));const lines=text.split('\n');let out=[],inList=null,inTable=false,tableRows=[];const flushList=()=>{if(inList){out.push(`</${inList}>`);inList=null}};const flushTable=()=>{if(inTable&&tableRows.length>0){let html='<div class="md-table-wrap"><table>';const headerRow=tableRows[0]||[];html+='<thead><tr>'+headerRow.map(c=>`<th>${inlineMarkdown(c)}</th>`).join('')+'</tr></thead>';if(tableRows.length>1){html+='<tbody>';for(let i=1;i<tableRows.length;i++){html+='<tr>'+(tableRows[i]||[]).map(c=>`<td>${inlineMarkdown(c)}</td>`).join('')+'</tr>'}html+='</tbody>'}html+='</table></div>';out.push(html);inTable=false;tableRows=[]}};const inlineMarkdown=s=>{let res=esc(s);res=res.replace(/`([^`]+)`/g,'<code>$1</code>');res=res.replace(/\*\*([^*]+)\*\*/g,'<strong>$1</strong>');res=res.replace(/__([^_]+)__/g,'<strong>$1</strong>');res=res.replace(/(^|[^\*])\*([^*]+)\*([^\*]|$)/g,'$1<em>$2</em>$3');res=res.replace(/(^|[^_])_([^_]+)_([^_]|$)/g,'$1<em>$2</em>$3');res=res.replace(/\[([^\]]+)\]\(([^)]+)\)/g,(_,label,href)=>{const safe=safeMarkdownHref(href);return safe?`<a href="${safe}" target="_blank" rel="noopener noreferrer">${label}</a>`:`<span class="md-unsafe-link">${label}</span>`});res=res.replace(/\[((?:TEST|DOC|COND|MED|EVENT|VISIT|PERSON|TEXT|ACTION|CORR)-?[^\]]*)\]/g,'<span class="md-ref">[$1]</span>');return res};for(let i=0;i<lines.length;i++){let line=lines[i],trimmed=line.trim();if(trimmed.startsWith('|')&&trimmed.endsWith('|')){flushList();if(/^\|[\s\-:|]+\|$/.test(trimmed))continue;const cells=trimmed.slice(1,-1).split('|').map(c=>c.trim());if(!inTable){inTable=true;tableRows=[]}tableRows.push(cells);continue}else flushTable();if(!trimmed){flushList();continue}if(/^(\-{3,}|\*{3,}|_{3,})$/.test(trimmed)){flushList();out.push('<hr class="md-hr">');continue}const headerMatch=trimmed.match(/^(#{1,6})\s+(.*)$/);if(headerMatch){flushList();const level=headerMatch[1].length,content=inlineMarkdown(headerMatch[2]);out.push(`<h${level} class="md-h md-h${level}">${content}</h${level}>`);continue}if(trimmed.startsWith('>')){flushList();out.push(`<blockquote class="md-quote">${inlineMarkdown(trimmed.replace(/^>\s*/,''))}</blockquote>`);continue}const ulMatch=line.match(/^(\s*)[\*\-]\s+(.*)$/);if(ulMatch){if(inList!=='ul'){flushList();out.push('<ul class="md-ul">');inList='ul'}out.push(`<li>${inlineMarkdown(ulMatch[2])}</li>`);continue}const olMatch=line.match(/^(\s*)\d+\.\s+(.*)$/);if(olMatch){if(inList!=='ol'){flushList();out.push('<ol class="md-ol">');inList='ol'}out.push(`<li>${inlineMarkdown(olMatch[2])}</li>`);continue}flushList();out.push(`<p class="md-p">${inlineMarkdown(line)}</p>`)}flushList();flushTable();return `<div class="md-content">${out.join('')}</div>`}catch(e){console.error('renderMarkdown error:',e);return `<pre style="white-space:pre-wrap;font:14px/1.6 ui-sans-serif,system-ui;margin:0">${esc(src)}</pre>`}}
function copyMessageText(btn,id){const text=state.currentMessages?.[id]||'';if(!text)return toast('Nothing to copy');navigator.clipboard.writeText(text).then(()=>{const old=btn.innerHTML;btn.innerHTML='<span>✓</span> Copied';btn.classList.add('copied');setTimeout(()=>{btn.innerHTML=old;btn.classList.remove('copied')},1800);toast('Response copied to clipboard')}).catch(e=>{err('Could not copy: '+e)})}
function copyLastAI(){const d=state.lastAI;if(!d||!d.text)return toast('No response to copy');navigator.clipboard.writeText(d.text).then(()=>{toast('Latest response copied to clipboard')}).catch(e=>{err('Could not copy: '+e)})}
function changePlanValue(value,field=''){if(value===null||value===undefined||value==='')return '—';if(field==='person_id'){const p=state.people.find(x=>Number(x.id)===Number(value));return p?`${esc(p.name)} (#${esc(value)})`:`Person #${esc(value)}`}if(typeof value==='object')return esc(JSON.stringify(value));return esc(String(value))}
function changePlanHTML(plan){
  const p=plan||{},ops=Array.isArray(p.operations)?p.operations:[],status=String(p.status||'proposed'),risk=String(p.risk_level||'medium'),statusText=status.replaceAll('_',' '),warnings=Array.isArray(p.warnings)?p.warnings:[];
  const opLabel={create:'Add record',update:'Correct record',resolve:'Resolve lifecycle',schedule:'Schedule follow-up',reclassify:'Correct record type',merge:'Merge duplicates',link:'Link records',unlink:'Unlink records',void:'Remove erroneous record',restore:'Restore historical record',assert_correction:'Preserve clinical correction'};
  const cards=ops.map((op,i)=>{
    const changes=op.changes||{},kind=String(op.operation||'update'),isCreate=kind==='create',isSchedule=kind==='schedule',isMerge=kind==='merge',isReclassify=kind==='reclassify',isCorrection=kind==='assert_correction',isRelation=kind==='link'||kind==='unlink',opRisk=String(op.risk_level||'medium');
    let before=isMerge?(op.before?.target||{}):(isReclassify||isCorrection?{}:(isCreate?{}:(op.before||{}))),after=isMerge?(op.after?.target||op.after||{}):(isReclassify?(op.after?.target||{}):(op.after||{}));
    const fields=Object.keys(changes).filter(f=>f!=='_provenance');
    let headline=`${opLabel[kind]||kind}: ${op.entity_type}${op.entity_id?` #${op.entity_id}`:''}`;
    if(isCorrection)headline=`Preserve correction: ${changes.concept||'clinical interpretation'}`;
    if(isMerge)headline=`Merge ${op.entity_type} #${op.entity_id} into #${op.target_entity_id}`;
    if(isReclassify)headline=`Correct ${op.entity_type} #${op.entity_id} → ${op.target_entity_type}${op.target_entity_id?` #${op.target_entity_id}`:''}`;
    if(isRelation){
      const src=op.entity_operation_key?`new ${op.entity_type} (${op.entity_operation_key})`:`${op.entity_type} #${op.entity_id}`;
      const dst=op.target_operation_key?`new ${op.target_entity_type} (${op.target_operation_key})`:`${op.target_entity_type} #${op.target_entity_id}`;
      headline=`${kind==='link'?'Link':'Unlink'} ${src} ${op.relation_type||'related to'} ${dst}`;
    }
    let diff='';
     if(fields.length){diff=`<div class="change-diff-wrap table-shell"><table class="change-diff-table"><thead><tr><th>Field</th><th>${isCreate||isSchedule||isReclassify||isCorrection?'Current / source':'Before'}</th><th>After</th></tr></thead><tbody>${fields.map(f=>`<tr><td><b>${esc(f.replaceAll('_',' '))}</b></td><td class="diff-before">${changePlanValue(before[f],f)}</td><td class="diff-after">${changePlanValue(after[f]??changes[f],f)}</td></tr>`).join('')}</tbody></table></div>`}
     else if(isCreate)diff='<div class="small muted">A missing canonical fact will be added after approval.</div>';
     else if(isSchedule)diff='<div class="small muted">The follow-up schedule will be applied through the action lifecycle and audited after approval.</div>';
    else if(isCorrection)diff='<div class="small muted">This preserves the approved interpretation correction for future AI summaries without rewriting the original document.</div>';
    else if(isMerge)diff='<div class="small muted">The source history is preserved in revisions/relationships while the duplicate canonical row is absorbed.</div>';
    else if(isReclassify)diff='<div class="small muted">The original representation stays auditable and will point to the correct canonical record.</div>';
    else if(isRelation)diff=`<div class="small muted">No clinical field is rewritten; the ${esc(op.relation_type||'relationship')} relationship will be ${kind==='link'?'recorded':'removed'}.</div>`;
    const refs=(op.source_refs||[]).map(r=>`<span class="source-ref">${esc(r)}</span>`).join('');
    return `<div class="change-operation" data-operation-id="${esc(op.id)}"><div class="change-operation-head"><span><b>${i+1}. ${esc(headline)}</b></span><span class="badge ${esc(opRisk==='high'?'danger':opRisk==='medium'?'review_ready':'documented')}">${esc(opRisk)} risk</span></div>${diff}<div class="small muted"><b>Why:</b> ${esc(op.reason||'Not stated')}</div>${refs?`<div class="source-ref-row">Evidence: ${refs}</div>`:''}</div>`;
  }).join('');
  const actions=status==='proposed'&&ops.length?`<div class="change-plan-actions"><button class="primary" ${actionAttrs('acceptAIChangePlan',[Number(p.id)], 'click')}>✓ Approve coherent change</button><button class="secondary" ${actionAttrs('rejectAIChangePlan',[Number(p.id)], 'click')}>Reject plan</button><button class="ghost" data-action="focusAIRevision">Revise in chat</button></div>`:'';
  return `<div class="change-plan-card" data-change-plan="${esc(p.id)}"><div class="change-plan-top"><div><div class="change-plan-title">Proposed clinical record change</div><div class="small muted">Plan #${esc(p.id)} · ${esc(statusText)} · derived reconciliation happens automatically after approval</div></div><span class="badge ${esc(risk==='high'?'danger':risk==='medium'?'review_ready':'documented')}">${esc(risk)} risk</span></div><div class="change-plan-summary">${esc(p.summary||p.clarification||'No changes were identified.')}</div>${p.clarification?`<div class="notice warn"><b>Clarification needed:</b> ${esc(p.clarification)}</div>`:''}${warnings.length?`<div class="notice warn"><b>Review notes</b><ul>${warnings.map(w=>`<li>${esc(w)}</li>`).join('')}</ul></div>`:''}${cards||'<div class="empty">No record operation is ready to review.</div>'}${actions}</div>`
}
function changePlanMessageHTML(m){const meta=m.metadata||{},plan=meta.change_plan||{};const refs=(m.source_refs||[]).map(r=>`<span class="source-ref">${esc(r)}${meta.source_ref_details?.[r]?` <span class="small muted">— ${esc(meta.source_ref_details[r])}</span>`:''}</span>`).join('');return `<div class="chat-row assistant"><div class="chat-bubble assistant ${meta.response_type==='clarification'?'clarification':''}"><div class="chat-head"><div class="chat-role">${meta.response_type==='clarification'?'Clarification needed':'Change proposal'}</div><button type="button" class="copy-bubble-btn" title="Copy response" ${actionAttrs('copyMessageText',[m.id], 'click')}><span>📋</span> Copy</button></div>${changePlanHTML(plan)}${refs?`<div class="source-ref-row">${refs}</div>`:''}</div></div>`}
async function acceptAIChangePlan(id){if(!confirm('Apply this coherent clinical change? The approved facts will be audited and related pending/derived state will reconcile automatically.'))return;try{const d=await post(`/api/ai/change-plan/${id}/accept`,{});toast('Clinical change applied, audited, and reconciled.');const detail=await api('/api/ai/session/'+state.currentAISession);state.aiSessions=await api('/api/ai/sessions');renderAISessionList();renderAIThread(detail)}catch(e){err(e)}}
async function rejectAIChangePlan(id){if(!confirm('Reject this proposal without changing the database?'))return;try{await post(`/api/ai/change-plan/${id}/reject`);toast('Change proposal rejected');const detail=await api('/api/ai/session/'+state.currentAISession);state.aiSessions=await api('/api/ai/sessions');renderAISessionList();renderAIThread(detail)}catch(e){err(e)}}
function focusAIRevision(){const q=$('#aiQuestion');if(q){q.focus();q.placeholder='Tell me what to revise in the proposed change plan…'}}
function aiMessageHTML(m){try{const meta=m.metadata||{},isUser=m.role==='user';if(isUser)return `<div class="chat-row user"><div class="chat-bubble user"><div class="chat-role">You</div><div class="chat-text">${esc(m.content)}</div></div></div>`;let body='';if(meta.output_format==='dataset'){try{const ds=typeof m.content==='object'?m.content:JSON.parse(m.content||'{}'),cols=Array.isArray(ds.columns)?ds.columns:[],rows=Array.isArray(ds.rows)?ds.rows:[];body=`<div class="dataset-wrap"><table><thead><tr>${cols.map(c=>`<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr>${(Array.isArray(r)?r:[]).map(v=>`<td>${esc(v)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>${ds.notes?.length?`<div class="notice warn"><b>Notes</b><ul>${ds.notes.map(n=>`<li>${esc(n)}</li>`).join('')}</ul></div>`:''}`}catch(e){body=renderMarkdown(m.content)}}else body=renderMarkdown(m.content);let sRefs=[];if(Array.isArray(m.source_refs))sRefs=m.source_refs;else if(typeof m.source_refs==='string'){try{const p=JSON.parse(m.source_refs);if(Array.isArray(p))sRefs=p}catch{}}const refDetails=meta.source_ref_details||{};const refs=sRefs.length?`<div class="source-ref-row">${sRefs.map(r=>`<span class="source-ref">${esc(r)}${refDetails[r]?` <span class="small muted">— ${esc(refDetails[r])}</span>`:''}</span>`).join('')}</div>`:'';const label=meta.response_type==='clarification'?'Clarification needed':meta.output_format==='doctor_brief'?'Clinician brief':meta.output_format==='handoff'?'Handoff':meta.output_format==='dataset'?'Dataset':'Health Hub';return `<div class="chat-row assistant"><div class="chat-bubble assistant ${meta.response_type==='clarification'?'clarification':''}"><div class="chat-head"><div class="chat-role">${esc(label)}</div><button type="button" class="copy-bubble-btn" title="Copy response" ${actionAttrs('copyMessageText',[m.id], 'click')}><span>📋</span> Copy</button></div>${body}${refs}</div></div>`}catch(e){console.error('aiMessageHTML error:',e);return `<div class="chat-row assistant"><div class="chat-bubble assistant"><div class="chat-role">Health Hub</div><pre style="white-space:pre-wrap;font:14px/1.6 ui-sans-serif,system-ui;margin:0">${esc(m.content||'')}</pre></div></div>`}}
function renderAIThread(data){const box=$('#aiThread');if(!box)return;const msgs=data?.messages||[];state.currentMessages={};msgs.forEach(m=>{state.currentMessages[m.id]=m.content});box.innerHTML=msgs.length?msgs.map(m=>m.metadata?.change_plan?changePlanMessageHTML(m):aiMessageHTML(m)).join(''):`<div class="ai-empty-chat"><div class="ai-empty-icon" aria-hidden="true">✦</div><div class="ai-empty-kicker">Evidence-first health assistant</div><b>What would you like to understand?</b><span>Ask about the records you have stored. Health Hub keeps answers grounded in source documents, preserves uncertainty, and never replaces clinical advice.</span><div class="ai-empty-prompts"><button type="button" data-action="aiSuggestion" data-action-args="%5B%22Compare%20the%20documented%20cardiovascular%20history%20across%20the%20selected%20people%20and%20identify%20shared%20findings%2C%20age%2Ftiming%20differences%2C%20missing%20evidence%2C%20and%20questions%20worth%20taking%20to%20a%20clinician.%20Do%20not%20diagnose%20or%20claim%20genetic%20inheritance.%22%5D"><span>⌁</span><strong>Compare family patterns</strong><small>Shared findings, timing, and gaps</small></button><button type="button" data-action="aiSuggestion" data-action-args="%5B%22Create%20a%20chronological%20summary%20of%20medication%20changes%20for%20the%20selected%20people%2C%20preserving%20uncertainty%20and%20source%20references.%22%5D"><span>↕</span><strong>Trace medication changes</strong><small>Build a clear timeline</small></button><button type="button" data-action="aiSuggestion" data-action-args="%5B%22Build%20a%20dataset%20of%20the%20relevant%20lab%20results%20over%20time%20for%20the%20selected%20people%2C%20with%20dates%2C%20values%2C%20units%2C%20and%20source%20references.%22%5D"><span>▦</span><strong>Explore lab results</strong><small>Turn records into a table</small></button></div></div>`;box.scrollTop=box.scrollHeight;const title=$('#aiSessionTitle');if(title)title.textContent=data?.session?.title||'New investigation'}
function renderAISessionList(){const box=$('#aiSessionList');if(box)box.innerHTML=aiSessionListHTML()}
function renderAITurnActions(){const box=$('#aiTurnActions'),d=state.lastAI;if(!box)return;if(!d){box.innerHTML='';return}if(d.output_format==='dataset'&&d.dataset)box.innerHTML=`<div class="toolbar"><button class="secondary smallbtn" data-action="copyLastAI">📋 Copy response</button><button class="secondary smallbtn" data-action="downloadDatasetCSV">Download latest CSV</button><button class="secondary smallbtn" data-action="saveLastAI" data-action-args="%5B%22json%22%5D">Save latest dataset</button></div>`;else box.innerHTML=`<div class="toolbar"><button class="secondary smallbtn" data-action="copyLastAI">📋 Copy response</button><button class="secondary smallbtn" data-action="saveLastAI" data-action-args="%5B%22markdown%22%5D">Save latest response</button></div>`}
async function aiWorkspace(focusPid=null){await refreshStatus();state.aiSessions=await api('/api/ai/sessions');let current=null;if(state.currentAISession){try{current=await api('/api/ai/session/'+state.currentAISession)}catch(e){state.currentAISession=null}}
const selected=current?.session?.person_ids||(focusPid!=null?[focusPid]:[]);const isCodex=state.status?.ai_codex,isCloud=state.status?.ai_cloud;const engineLabel=isCodex?(state.status?.active_provider_name?`${state.status.active_provider_name} · ChatGPT`:'Codex · ChatGPT'):(isCloud?(state.status?.active_provider_name?`${state.status.active_provider_name} · Cloud`:'Cloud API'):'Local Model (offline)');const engineBadgeClass=isCodex?'review_ready':isCloud?'user_verified':'documented';$('#main').className='ai-page';$('#main').innerHTML=`<div class="ai-layout"><aside class="ai-sidebar-card"><div class="ai-sidebar-top"><div class="ai-brand-lockup"><span class="ai-brand-mark" aria-hidden="true">✦</span><div><div class="eyebrow">Ask Health Hub</div><div class="ai-brand-title">Investigations</div><div class="ai-brand-subtitle">A calm, source-grounded workspace</div></div></div><button class="primary smallbtn" data-action="newAIInvestigation">＋ New</button></div><div class="ai-sidebar-section"><div class="ai-sidebar-section-head"><div class="label">Recent investigations</div><span class="ai-count">${(state.aiSessions||[]).length}</span></div><div id="aiSessionList" class="ai-session-list">${aiSessionListHTML()}</div></div><div class="ai-context-card"><div class="ai-context-head"><span class="ai-context-icon">◉</span><div><b>Conversation context</b><small>Choose records to include</small></div></div><div class="ai-context-value">${selected.length?`${selected.length} ${selected.length===1?'person':'people'} selected`:'No people selected yet'}</div><div class="ai-context-note">Only documented vault evidence is retrieved for this investigation.</div></div><div class="ai-sidebar-section ai-people-section"><div class="ai-sidebar-section-head"><div class="label">Include people</div><button class="ghost smallbtn ai-select-all" data-action="selectAllAI">Select all</button></div><div class="ai-people-list">${state.people.map(p=>`<label class="person-check"><input class="ai-person" type="checkbox" value="${p.id}" ${selected.includes(p.id)?'checked':''}> <span><b>${esc(p.name)}</b> <span class="small muted">${esc(p.relation)}</span></span></label>`).join('')}${!selected.length?`<div class="small muted ai-no-people">No one selected.</div>`:''}</div></div><div class="ai-sidebar-section ai-format-section"><label><span class="field-label">Response format</span><select id="aiFormat"><option value="answer">Conversation answer</option><option value="doctor_brief">Clinician review brief</option><option value="dataset">Dataset / table</option><option value="handoff">External AI handoff</option></select></label></div><div class="ai-engine-footer"><span class="badge ${engineBadgeClass}">${esc(engineLabel)}</span><div class="tiny muted">Records-grounded evidence only</div></div></aside><section class="ai-conversation"><div class="ai-conversation-head"><div class="ai-title-wrap"><span class="ai-live-dot" aria-hidden="true"></span><div><h2 id="aiSessionTitle">${esc(current?.session?.title||'New investigation')}</h2><span class="ai-title-meta">Fresh evidence retrieval · recent context</span></div></div><div class="ai-header-badge"><span>⌁</span> Private vault</div></div><div id="aiThread" class="ai-thread"></div><div id="aiTurnActions" class="ai-turn-actions"></div><div class="ai-composer"><div class="ai-composer-label"><div><b>Ask about your records</b><span>Use plain language. Press Ctrl&nbsp;↵ to send.</span></div><span class="ai-composer-hint">Source references included</span></div><textarea id="aiQuestion" placeholder="Try: What changed in my LDL results after 2018?"></textarea><div class="prompt-footer"><div class="pillrow"><button class="ghost smallbtn" data-action="aiSuggestion" data-action-args="%5B%22Compare%20the%20documented%20cardiovascular%20history%20across%20the%20selected%20people%20and%20identify%20shared%20findings%2C%20age%2Ftiming%20differences%2C%20missing%20evidence%2C%20and%20questions%20worth%20taking%20to%20a%20clinician.%20Do%20not%20diagnose%20or%20claim%20genetic%20inheritance.%22%5D">Family pattern review</button><button class="ghost smallbtn" data-action="aiSuggestion" data-action-args="%5B%22Create%20a%20chronological%20summary%20of%20medication%20changes%20for%20the%20selected%20people%2C%20preserving%20uncertainty%20and%20source%20references.%22%5D">Medication chronology</button><button class="ghost smallbtn" data-action="aiSuggestion" data-action-args="%5B%22Build%20a%20dataset%20of%20the%20relevant%20lab%20results%20over%20time%20for%20the%20selected%20people%2C%20with%20dates%2C%20values%2C%20units%2C%20and%20source%20references.%22%5D">Lab dataset</button></div><button class="primary ai-send-btn" id="askBtn"><span>Send</span><span aria-hidden="true">↗</span></button></div></div></section></div>`;renderAIThread(current);renderAITurnActions();$('#askBtn').onclick=e=>submitAI(e.currentTarget);$('#aiQuestion').onkeydown=e=>{if((e.ctrlKey||e.metaKey)&&e.key==='Enter'){e.preventDefault();$('#askBtn').click()}}}
async function submitAI(btn){const isCodex=state.status?.ai_codex,isCloud=state.status?.ai_cloud,busyLabel=isCodex?'Generating with Codex…':isCloud?'Generating…':'Working locally…';await busy(btn,async()=>{const q=$('#aiQuestion').value.trim();if(!q)throw new Error('Enter a question');const pids=$$('.ai-person:checked').map(x=>Number(x.value));if(!pids.length)throw new Error('Select at least one person');const selectedFormat=$('#aiFormat').value;const outputFormat=selectedFormat==='answer'?'auto':selectedFormat;toast(isCodex?'Retrieving records & querying Codex…':isCloud?'Retrieving records & querying cloud AI…':'Retrieving records & running local AI…',5000);const d=await post('/api/ai/ask',{session_id:state.currentAISession,person_ids:pids,question:q,output_format:outputFormat});state.currentAISession=d.session_id;state.lastAI={...d,person_ids:pids,question:q};$('#aiQuestion').value='';state.aiSessions=await api('/api/ai/sessions');renderAISessionList();const detail=await api('/api/ai/session/'+d.session_id);renderAIThread(detail);renderAITurnActions()},busyLabel).catch(err)}
function newAIInvestigation(){state.currentAISession=null;state.lastAI=null;aiWorkspace().catch(err)}
async function openAISession(id){state.currentAISession=Number(id);state.lastAI=null;try{const detail=await api('/api/ai/session/'+id);const selected=detail.session.person_ids||[];$$('.ai-person').forEach(c=>c.checked=selected.includes(Number(c.value)));renderAIThread(detail);renderAISessionList();renderAITurnActions()}catch(e){err(e)}}
function aiSuggestion(s){$('#aiQuestion').value=s;$('#aiQuestion').focus()}
function downloadDatasetCSV(){const ds=state.lastAI?.dataset;if(!ds)return;const q=v=>`"${String(v??'').replaceAll('"','""')}"`;const lines=[(ds.columns||[]).map(q).join(','),...(ds.rows||[]).map(r=>(r||[]).map(q).join(','))];const blob=new Blob([lines.join('\r\n')],{type:'text/csv'}),a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=(ds.title||'family-health-dataset').replace(/[^a-z0-9]+/gi,'_')+'.csv';a.click();URL.revokeObjectURL(a.href)}
async function saveLastAI(type){const d=state.lastAI;if(!d)return;let content=d.text||'';if(type==='json'&&d.dataset)content=JSON.stringify(d.dataset,null,2);try{const r=await post('/api/artifact',{title:d.dataset?.title||'Health Hub AI result',artifact_type:type,content,person_ids:d.person_ids,source_refs:d.source_refs});toast(`Saved artifact #${r.id}`)}catch(e){err(e)}}
let currentSettingsTab = 'backup';

function switchSettingsTab(tab){
  currentSettingsTab = tab;
  $$('.settings-nav-tab').forEach(t=>t.classList.toggle('active', t.dataset.tab===tab));
  $$('.settings-tab-panel').forEach(p=>p.hidden = (p.dataset.tabPanel!==tab));
}

async function settings(initialTab = null){
  if(initialTab) currentSettingsTab = initialTab;
  const [s, providers, apiKeys, st, backups, vault, mirror] = await Promise.all([
    api('/api/ai/settings'),
    api('/api/ai/providers'),
    api('/api/ai/api-keys'),
    api('/api/system/status'),
    api('/api/backups'),
    api('/api/vault/summary'),
    api('/api/mirror/status').catch(()=>({ok:false,configured:false,auto_sync:false,revisions:[],last_sync:null}))
  ]);
  state.providers = providers || [];
  state.apiKeys = apiKeys || [];
  state.backups = backups || [];
  state.vaultSummary = vault || {};
  state.mirror = mirror || {};
  const activeP = providers.find(p=>p.is_active) || providers[0] || {};
  const totalRecords = (vault.counts?.medications||0) + (vault.counts?.tests||0) + (vault.counts?.conditions||0) + (vault.counts?.visits||0);

  $('#main').innerHTML = `
    <div class="page-head">
      <div>
        <div class="eyebrow">Vault Management & Intelligence</div>
        <h1>Settings & Backups</h1>
        <p>Manage your single-scheme vault backups, safe rollback restores, and switch freely between cloud APIs and local AI engines.</p>
      </div>
      <div class="toolbar">
        <button class="primary" data-action="makeBackup">📦 Create Vault Backup</button>
      </div>
    </div>

    <div class="settings-nav-tabs">
      <button class="settings-nav-tab ${currentSettingsTab==='backup'?'active':''}" data-tab="backup" data-action="switchSettingsTab" data-action-args="%5B%22backup%22%5D">🛡 Vault & Backups</button>
      <button class="settings-nav-tab ${currentSettingsTab==='ai'?'active':''}" data-tab="ai" data-action="switchSettingsTab" data-action-args="%5B%22ai%22%5D">✦ AI Providers & Models</button>
      <button class="settings-nav-tab ${currentSettingsTab==='keys'?'active':''}" data-tab="keys" data-action="switchSettingsTab" data-action-args="%5B%22keys%22%5D">🔐 API Keys</button>
      <button class="settings-nav-tab ${currentSettingsTab==='storage'?'active':''}" data-tab="storage" data-action="switchSettingsTab" data-action-args="%5B%22storage%22%5D">💾 Storage & Evidence</button>
    </div>

    <!-- BACKUP & RESTORE TAB -->
    <div class="settings-tab-panel" data-tab-panel="backup" ${currentSettingsTab==='backup'?'':'hidden'}>
      <div class="backup-hero-card">
        <div class="backup-hero-head">
          <div>
            <h3>Single-Scheme Vault Protection</h3>
            <p>A single backup contains your entire SQLite database, original uploaded medical files, AI logs, and a cryptographic SHA-256 integrity manifest. Restores automatically create rollback snapshots so your data is never lost.</p>
          </div>
          <button class="primary" data-action="makeBackup" style="padding:10px 18px;font-size:13px;font-weight:700">📦 Backup Live Vault Now</button>
        </div>
        <div class="backup-scheme-badges">
          <div class="backup-scheme-badge"><span>✓</span> Atomic SQLite Snapshot</div>
          <div class="backup-scheme-badge"><span>✓</span> Medical Files Directory</div>
          <div class="backup-scheme-badge"><span>✓</span> SHA-256 Checksum Manifest</div>
          <div class="backup-scheme-badge"><span>✓</span> Auto Rollback on Restore</div>
          <div class="backup-scheme-badge"><span>✓</span> Zero-Cloud Local Privacy</div>
        </div>
        <div class="backup-stats-strip">
          <div class="backup-stat-box">
            <div class="stat-label">Patients</div>
            <div class="stat-val">${vault.counts?.persons||0}</div>
          </div>
          <div class="backup-stat-box">
            <div class="stat-label">Documents</div>
            <div class="stat-val">${vault.counts?.documents||0}</div>
          </div>
          <div class="backup-stat-box">
            <div class="stat-label">Structured Records</div>
            <div class="stat-val">${totalRecords}</div>
          </div>
          <div class="backup-stat-box">
            <div class="stat-label">Medical Files</div>
            <div class="stat-val">${vault.medical_files_count||0} <span class="small muted">(${vault.medical_files_size_mb||0} MB)</span></div>
          </div>
          <div class="backup-stat-box">
            <div class="stat-label">Live Database</div>
            <div class="stat-val">${vault.db_size_mb||0} MB</div>
          </div>
          <div class="backup-stat-box">
            <div class="stat-label">Total Vault Footprint</div>
            <div class="stat-val">${vault.total_vault_size_mb||0} MB</div>
          </div>
        </div>
      </div>

      <div class="backup-grid">
        <div class="backup-card">
          <div>
            <h3>Vault Storage & External Copies</h3>
            <p>Backups are stored inside your private local vault directory. You can download any archive directly to your computer or an external encrypted USB drive.</p>
          </div>
          <div class="toolbar" style="margin-top:10px;gap:8px">
            <button class="primary" data-action="makeBackup">📦 Create New Backup</button>
            ${backups.length ? `<button class="secondary" ${actionAttrs('downloadBackup',[backups[0].name], 'click')}>📥 Download Latest (${backups[0].size_mb} MB)</button>` : ''}
          </div>
        </div>
        <div class="backup-card">
          <div>
            <h3>Import & Safe Restore</h3>
            <p>Select or drop any <code>.zip</code> vault backup package. You can preview and inspect its contents before confirming restore.</p>
          </div>
          <div class="backup-drop-zone" id="backupDropZone" data-action="backupDropZone" data-action-event="*">
            <input type="file" id="backupFileInput" accept=".zip" data-action="handleBackupUpload" data-action-event="change">
            <div class="backup-drop-title">📂 Drop backup zip here or click to browse</div>
            <div class="backup-drop-sub">Safe preview & integrity check runs before any restore</div>
          </div>
        </div>
      </div>

      <!-- CLOUD MIRROR HUB -->
      <div class="mirror-hub-card" id="mirrorHubCard">
        <div class="mirror-hub-head">
          <div class="mirror-hub-title">
            <span class="mirror-hub-icon">☁</span>
            <div>
              <h3>Cloud Folder Mirror</h3>
              <p>Incrementally sync your vault to any local or cloud-synced folder (Google Drive, OneDrive, Dropbox). Only new and changed files are copied — unchanged medical documents are never re-uploaded.</p>
            </div>
          </div>
          <div class="mirror-hub-badges">
            <div class="mirror-scheme-badge"><span>✓</span> Incremental File Sync</div>
            <div class="mirror-scheme-badge"><span>✓</span> 3-Version DB History</div>
            <div class="mirror-scheme-badge"><span>✓</span> Anti-Wipe Guard</div>
            <div class="mirror-scheme-badge"><span>✓</span> Auto-Sync on Change</div>
          </div>
        </div>

        ${(()=>{
          const mpath = mirror.path || '';
          const autoSync = !!mirror.auto_sync;
          const isConfigured = !!mirror.configured;
          const lastSync = mirror.last_sync_at ? `Last synced: ${esc(mirror.last_sync_at)}` : 'Never synced';
          const statusLabel = !isConfigured ? 'Not Configured' : (mirror.healthy ? 'Synced' : 'Out of Sync');
          const statusCls = !isConfigured ? 'mirror-status-unconfigured' : (mirror.healthy ? 'mirror-status-synced' : 'mirror-status-stale');
          const revs = mirror.revisions || [];
          return `
          <div class="mirror-config-row">
            <div class="mirror-path-group">
              <div class="mirror-path-label">Mirror Folder</div>
              <div class="mirror-path-input-row">
                <input id="mirrorPathInput" class="mirror-path-input" type="text"
                  placeholder="e.g. C:\\Users\\You\\Google Drive\\FamilyHealthHub"
                  value="${esc(mpath)}"
                  data-action="onMirrorPathChange" data-action-event="change" />
                <button class="secondary" data-action="saveMirrorPath" id="mirrorSavePathBtn">Save Path</button>
              </div>
              ${mpath ? `<div class="mirror-last-sync">${esc(lastSync)}</div>` : ''}
            </div>
            <div class="mirror-status-group">
              <span class="mirror-status-pill ${statusCls}">${statusLabel}</span>
              <label class="mirror-toggle-label" title="When enabled, the mirror auto-syncs a few seconds after you make any data change in the app.">
                <input type="checkbox" id="mirrorAutoSyncToggle" ${autoSync?'checked':''} data-action="toggleAutoSync" data-action-event="change" />
                <span class="mirror-toggle-track"><span class="mirror-toggle-thumb"></span></span>
                <span class="mirror-toggle-text">Auto-sync on changes</span>
              </label>
            </div>
          </div>

          <div class="mirror-actions-row">
            <button class="primary" data-action="syncMirrorAction" data-action-args="%5Bfalse%5D" id="mirrorSyncBtn" ${!isConfigured?'disabled':''}>
              ⚡ Sync Cloud Folder Now
            </button>
            <button class="secondary" data-action="inspectMirrorModal" data-action-args="%5Bnull%5D" ${!isConfigured?'disabled':''}>
              🔍 Inspect Mirror
            </button>
            <button class="secondary" data-action="confirmMirrorRestore" data-action-args="%5Bnull%5D" ${!isConfigured?'disabled':''}>
              ↺ Restore from Mirror
            </button>
          </div>

          ${mirror.last_sync_stats ? `
          <div class="mirror-sync-stats">
            <span>Last sync: <b>${mirror.last_sync_stats.files_copied||0}</b> file(s) copied</span>
            <span>·</span>
            <span>DB updated: <b>${mirror.last_sync_stats.db_updated?'Yes':'No'}</b></span>
            <span>·</span>
            <span>Medical files: <b>${mirror.last_sync_stats.total_files||0}</b> in mirror</span>
          </div>` : ''}

          ${isConfigured && revs.length ? `
          <div class="mirror-revisions">
            <div class="mirror-revisions-head">📂 Retained Database Revisions (${revs.length}/3)</div>
            <div class="mirror-revisions-list">
              ${revs.map((r,i)=>`
                <div class="mirror-rev-row">
                  <div class="mirror-rev-info">
                    <span class="mirror-rev-index">#${revs.length-i}</span>
                    <span class="mirror-rev-name">${esc(r.filename)}</span>
                    <span class="mirror-rev-meta">${esc(r.created_at||'')} · ${r.size_mb||'?'} MB</span>
                    ${r.counts ? `<span class="mirror-rev-counts">${r.counts.persons||0} people · ${r.counts.documents||0} docs</span>` : ''}
                  </div>
                  <div class="mirror-rev-actions">
                    <button class="secondary smallbtn" ${actionAttrs('inspectMirrorModal',[r.filename], 'click')}>🔍 Inspect</button>
                    <button class="primary smallbtn" ${actionAttrs('confirmMirrorRestore',[r.filename], 'click')}>↺ Restore</button>
                  </div>
                </div>
              `).join('')}
            </div>
          </div>` : (isConfigured ? '<div class="mirror-revisions-empty">No retained revisions yet — they appear after your second sync.</div>' : '')}
        `;
        })()}
      </div>

      <div class="backup-table-card">
        <div class="backup-table-head">
          <div>
            <h3>Backup Archives (${backups.length})</h3>
            <div class="small muted">Stored in <code>${esc(st.data_home)}/backups</code> · Automatic retention keeps the newest 5 copies.</div>
          </div>
          <div class="toolbar">
            <button class="secondary smallbtn" data-action="settings">↻ Refresh</button>
          </div>
        </div>

        ${backups.length ? `
          <div class="backup-list">
            ${backups.map(b => {
              const isSnapshot = b.is_snapshot;
              const hasManifest = b.has_manifest;
              const s = b.summary || {};
              const pillLabel = isSnapshot ? 'Safety Snapshot' : (hasManifest ? 'Scheme 2.0' : (b.is_zip ? 'Zip Archive' : 'Legacy DB'));
              const pillClass = isSnapshot ? 'snapshot' : (hasManifest ? 'verified' : 'legacy');
              const summaryDetails = hasManifest && s.persons_count !== undefined 
                ? `${s.persons_count} ${s.persons_count===1?'person':'people'} · ${s.documents_count||0} docs · ${s.medical_files_count||0} files`
                : (b.label ? esc(b.label.replaceAll('_',' ')) : '');

              return `
                <div class="backup-row">
                  <div>
                    <div class="backup-row-name">
                      <span>${b.is_zip ? '📦' : '🗄'}</span>
                      <span>${esc(b.name)}</span>
                    </div>
                    <div class="backup-row-meta">
                      <span>Created: ${esc(b.created_at || b.modified_at)}</span>
                      ${summaryDetails ? `<span>·</span> <span>${esc(summaryDetails)}</span>` : ''}
                      ${b.app_version ? `<span>·</span> <span>v${esc(b.app_version)}</span>` : ''}
                    </div>
                  </div>
                  <div>
                    <div class="backup-row-pills">
                      <span class="backup-pill ${pillClass}">${pillLabel}</span>
                      ${b.size_mb ? `<span class="backup-pill">${b.size_mb} MB</span>` : ''}
                    </div>
                  </div>
                  <div class="backup-row-size small muted">
                    ${b.size_mb ? `${b.size_mb} MB` : '—'}
                  </div>
                  <div class="backup-row-actions">
                    ${b.is_zip ? `<button class="secondary smallbtn" ${actionAttrs('downloadBackup',[b.name], 'click')}>📥 Download</button>` : ''}
                    ${b.is_zip ? `<button class="secondary smallbtn" ${actionAttrs('inspectBackupModal',[b.name], 'click')}>🔍 Inspect</button>` : ''}
                    ${b.is_zip ? `<button class="secondary smallbtn" ${actionAttrs('verifyBackupAction',[b.name], 'click')}>🛡 Verify</button>` : ''}
                    ${b.is_zip ? `<button class="primary smallbtn" ${actionAttrs('confirmRestoreBackup',[b.name], 'click')}>↺ Restore</button>` : ''}
                    <button class="ghost smallbtn" style="color:var(--danger)" ${actionAttrs('deleteBackupAction',[b.name], 'click')}>🗑</button>
                  </div>
                </div>
              `;
            }).join('')}
          </div>
        ` : `
          <div class="empty">No backup archives found in your vault backups folder yet. Create your first backup above.</div>
        `}
      </div>
    </div>

    <!-- AI PROVIDERS TAB -->
    <div class="settings-tab-panel" data-tab-panel="ai" ${currentSettingsTab==='ai'?'':'hidden'}>
      <div class="settings-section">
        <div class="section-head">
          <div>
            <h2>AI Providers & Models</h2>
            <p style="margin:0">Add multiple AI endpoints (Gemini, OpenCode, Groq, OpenRouter, Ollama, local models) and switch between them with one click.</p>
          </div>
          <button class="primary" data-action="addProviderModal">＋ Add AI Provider</button>
        </div>
        <div class="api-key-shortcut">
          <div><div class="eyebrow">Credential manager</div><h3>Saved API keys</h3><p>Manage named credentials separately, then select one when configuring a provider.</p></div>
          <button class="secondary" type="button" data-action="switchSettingsTab" data-action-args="%5B%22keys%22%5D">Open API Key Manager →</button>
        </div>
        <div class="provider-grid">
          ${providers.map(p=>`
            <div class="provider-card ${p.is_active?'active':''}">
              <div>
                <div class="provider-head">
                  <div>
                    <h3>${esc(p.name)}</h3>
                    <span class="badge ${p.backend==='codex_app_server'?'review_ready':p.provider_type==='cloud'?'user_verified':'documented'}">${p.backend==='codex_app_server'?'ChatGPT / Codex':p.provider_type==='cloud'?'Cloud API':'Local Model'}</span>
                    ${p.backend==='google_gemini'?'<span class="badge user_asserted">Gemini</span>':(['opencode','opencode_zen'].includes(p.backend)?'<span class="badge review_ready">OpenCode · Free</span>':(p.backend==='groq'?'<span class="badge review_ready">Groq ⚡</span>':(p.backend==='openrouter'?'<span class="badge review_ready">OpenRouter · Free</span>':(p.backend==='codex_app_server'?'<span class="badge user_asserted">App Server</span>':''))))}
                  </div>
                </div>
                <div class="provider-meta">
                  <div><b>Text Model:</b> <code>${esc(p.text_model)}</code></div>
                  <div><b>Reasoning:</b> <code>${esc(p.reasoning_effort||'default')}</code></div>
                  <div><b>Endpoint:</b> <code>${esc(p.text_base_url)}</code></div>
                  <div><b>Authentication:</b> ${p.backend==='codex_app_server'?'<span style="color:var(--ok)">ChatGPT sign-in / plan limits</span>':p.api_key_configured?`<span style="color:var(--ok)">●●●●●●●● (${esc(p.api_key_name||'Saved key')})</span>`:(['opencode_zen','openrouter'].includes(p.backend)?'<span style="color:var(--danger)">Required: saved API key</span>':p.backend==='opencode'?'<span style="color:var(--muted)">Optional for Console free models</span>':'<span style="color:var(--muted)">None (Local/Free)</span>')}</div>
                  <div><b>Vision:</b> <span style="color:var(--muted)">Uses the same model, endpoint, reasoning, and key</span></div>
                </div>
                ${p.description?`<div class="provider-desc">${esc(p.description)}</div>`:''}
              </div>
              <div class="provider-footer">
                ${p.is_active?`<button type="button" class="btn smallbtn" disabled style="opacity:0.8;background:var(--ok);border-color:var(--ok)">Active Engine</button>`:`<button type="button" class="primary smallbtn" ${actionAttrs('activateProvider',[p.id], 'click')}>Activate</button>`}
                <button type="button" class="secondary smallbtn" ${actionAttrs('testProvider',[p.id], 'click')}>Test Text</button>
                <button type="button" class="secondary smallbtn" ${actionAttrs('testProvider',[p.id,'vision'], 'click')}>Test Vision</button>
                <button type="button" class="ghost smallbtn" ${actionAttrs('editProviderModal',[p.id], 'click')}>Edit</button>
                ${!p.is_active?`<button type="button" class="danger smallbtn" ${actionAttrs('deleteProvider',[p.id], 'click')}>Delete</button>`:''}
              </div>
            </div>
          `).join('')}
        </div>
        <form id="aiSettings" style="margin-top:16px;border-top:1px solid var(--line);padding-top:16px">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap">
            <label class="person-check"><input type="checkbox" name="enabled" ${s.enabled?'checked':''}> <b>Enable AI features in Family Health Hub</b></label>
            <div class="toolbar">
              <button class="secondary">Save status</button>
              <button type="button" class="danger" data-action="stopAI">Stop local runtime</button>
            </div>
          </div>
        </form>
        <div class="status-grid" style="margin-top:14px">
          <div class="status-tile"><b>Active Provider</b><span>${esc(activeP.name||'None')}</span></div>
           <div class="status-tile"><b>Mode</b><span>${st.ai_codex?'Codex · ChatGPT':st.ai_cloud?'Cloud API':'Local (llama.cpp)'}</span></div>
           <div class="status-tile"><b>Server Status</b><span>${st.text_server_running?(st.ai_codex?'Codex App Server':st.ai_cloud?'Cloud Active':'Running'):'Stopped / On Demand'}</span></div>
        </div>
      </div>
    </div>

    <!-- API KEY MANAGER TAB -->
    <div class="settings-tab-panel" data-tab-panel="keys" ${currentSettingsTab==='keys'?'':'hidden'}>
      <div class="settings-section api-key-manager">
        <div class="section-head">
          <div>
            <div class="eyebrow">Credential manager</div>
            <h2>API Keys</h2>
            <p>Store provider credentials under recognizable names. Secret values are never displayed after saving.</p>
          </div>
          <span class="badge user_verified">${apiKeys.length} saved ${apiKeys.length===1?'credential':'credentials'}</span>
        </div>
        <div class="notice">🔒 Keys stay in your private local vault. Providers only receive the credential selected for them.</div>
        <form id="savedApiKeyForm" class="api-key-add-form">
          <label><span class="field-label">Key name / ID</span><input name="name" required placeholder="e.g. Personal Gemini"></label>
          <label><span class="field-label">API key</span><input type="password" name="api_key" required placeholder="Paste the key once"></label>
          <button class="primary" type="submit">＋ Save API key</button>
        </form>
      </div>
      <div class="settings-section api-key-manager">
        <div class="section-head"><div><h2>Saved credentials</h2><p>Rename a credential without changing its secret. Delete only keys you no longer need.</p></div></div>
        ${apiKeys.length ? `<div class="api-key-table-wrap"><table class="api-key-table"><thead><tr><th>Name</th><th>Status</th><th>Provider usage</th><th>Added</th><th>Actions</th></tr></thead><tbody>${apiKeys.map(k=>`<tr><td><div class="api-key-name"><span class="api-key-icon">🔑</span><div><b>${esc(k.name)}</b><div class="small muted">Secret hidden</div></div></div></td><td><span class="badge active">Configured</span></td><td>${k.provider_count||0} provider${Number(k.provider_count)===1?'':'s'}${k.active_provider_count?`<div class="small muted">${k.active_provider_count} active</div>`:''}</td><td class="small muted">${esc((k.created_at||'').replace('T',' ').slice(0,16)||'—')}</td><td><div class="toolbar"><button type="button" class="secondary smallbtn" ${actionAttrs('renameApiKey',[k.id], 'click')}>✎ Rename</button><button type="button" class="danger smallbtn" ${actionAttrs('deleteApiKey',[k.id], 'click')}>Delete</button></div></td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">No saved API keys yet. Add one above to make it available in provider setup.</div>'}
      </div>
    </div>

    <!-- STORAGE & EVIDENCE TAB -->
    <div class="settings-tab-panel" data-tab-panel="storage" ${currentSettingsTab==='storage'?'':'hidden'}>
      <div class="settings-section">
        <h2>Private Vault Storage</h2>
        <p>Your database and original medical documents are stored in your user data directory outside the program installation so app upgrades never overwrite them.</p>
        <div class="status-grid">
          <div class="status-tile"><b>Data folder</b><span title="${esc(st.data_home)}">${esc(st.data_home)}</span></div>
          <div class="status-tile"><b>Free disk space</b><span>${st.free_gb} GB</span></div>
          <div class="status-tile"><b>App version</b><span>${esc(st.version)}</span></div>
        </div>
      </div>
      <div class="settings-section">
        <h2>Evidence Labels & Clinical Verification</h2>
        <p>
          <b>documented</b> — supported by a verifiable source and reviewed by you.<br>
          <b>user asserted</b> — entered or confirmed directly by you.<br>
          <b>AI derived</b> — generated organizational material that requires check.<br>
          <b>unverified</b> — uncertain transcription or extraction that must not be treated as clinical fact.
        </p>
      </div>
    </div>
  `;

  const aiForm = $('#aiSettings');
  if (aiForm) {
    aiForm.onsubmit = async e => {
      e.preventDefault();
      const fd = new FormData(e.target), o = Object.fromEntries(fd.entries());
      o.enabled = e.target.enabled.checked;
      try {
        await post('/api/ai/settings', o);
        toast('AI status updated');
        await refreshStatus();
        settings();
      } catch (x) {
        err(x);
      }
    };
  }
  const keyForm = $('#savedApiKeyForm');
  if (keyForm) keyForm.onsubmit = async e => {
    e.preventDefault();
    try {
      await post('/api/ai/api-key', Object.fromEntries(new FormData(e.target).entries()));
      toast('API key saved');
      settings('ai');
    } catch (x) { err(x); }
  };
}

async function deleteApiKey(id){
  if(!confirm('Delete this saved API key? Providers using it will stop authenticating until another key is selected.'))return;
  try{await post(`/api/ai/api-key/${id}/delete`,{});toast('API key deleted');settings('ai');}catch(e){err(e)}
}

async function renameApiKey(id){
  const key=(state.apiKeys||[]).find(k=>Number(k.id)===Number(id));
  if(!key)return;
  const name=prompt('New name for this saved API key:',key.name);
  if(name===null||!name.trim()||name.trim()===key.name)return;
  try{await post(`/api/ai/api-key/${id}/edit`,{name:name.trim()});toast('API key name updated');settings('ai');}catch(e){err(e)}
}

function savedApiKeyOptions(selected=''){
  return `<option value="">${selected?'No saved key':'No API key / local'}</option>`+
    (state.apiKeys||[]).map(k=>`<option value="${k.id}" ${String(k.id)===String(selected)?'selected':''}>${esc(k.name)}</option>`).join('');
}

const GROQ_MODELS=[
  {id:'llama-3.3-70b-versatile',label:'Llama 3.3 70B Versatile',description:'Ultra-fast 70B text reasoning and clinician briefs on Groq LPU hardware.'},
  {id:'qwen/qwen3.6-27b',label:'Qwen 3.6 27B',description:'Fast cloud model with strong South Asian medical and Bengali multilingual support.'}
];
const groqModelOptions=(selected='')=>GROQ_MODELS.map(m=>`<option value="${m.id}" ${m.id===selected?'selected':''}>${m.label}</option>`).join('');
const groqModelInfo=id=>GROQ_MODELS.find(m=>m.id===id)||GROQ_MODELS[0];
const OPENCODE_BASE_URL='https://opencode.ai/zen/v1';
const OPENCODE_DEFAULT_MODEL='big-pickle';
const opencodeModelOptions=(selected='')=>{
  const models=state.openCodeModels||[];
  if(!models.length){const id=selected||OPENCODE_DEFAULT_MODEL;return `<option value="${esc(id)}" selected>${esc(id)} (catalog unavailable)</option>`}
  const hasSelected=models.some(m=>m.id===selected);
  return (hasSelected?'':`<option value="${esc(selected||OPENCODE_DEFAULT_MODEL)}" selected>${esc(selected||OPENCODE_DEFAULT_MODEL)} (current)</option>`)+
    models.map(m=>`<option value="${esc(m.id)}" ${m.id===selected?'selected':''}>${esc(m.label||m.id)}</option>`).join('');
};
const opencodeModelInfo=id=>(state.openCodeModels||[]).find(m=>m.id===id)||{id:id||OPENCODE_DEFAULT_MODEL};
async function loadOpenCodeModels(selectId='p_opencode_model', selected=''){
  const select=document.getElementById(selectId); if(!select)return;
  const current=selected||select.value||OPENCODE_DEFAULT_MODEL;
  select.disabled=true;
  try{
    const data=await api('/api/ai/opencode/models');
    if(!data.ok)throw new Error(data.error||'Could not load OpenCode models');
    state.openCodeModels=data.models||[];
    select.innerHTML=opencodeModelOptions(current);
    select.value=current&&[...select.options].some(o=>o.value===current)?current:(select.options[0]?.value||current);
    select.title=data.updated_at?`Catalog refreshed ${new Date(data.updated_at*1000).toLocaleTimeString()}`:'Catalog refreshed';
  }catch(e){
    if(!select.options.length)select.innerHTML=`<option value="${esc(current)}" selected>${esc(current)} (catalog unavailable)</option>`;
    select.title=`Could not refresh model catalog: ${e.message||e}`;
  }finally{select.disabled=false}
}
function bindOpenCodeSelector(selectId='p_opencode_model', textId='p_text_model'){
  const select=document.getElementById(selectId); if(!select)return;
  select.onchange=()=>{const text=document.getElementById(textId);if(text)text.value=select.value};
}
const OPENROUTER_BASE_URL='https://openrouter.ai/api/v1';
const openRouterModelOptions=(selected='')=>{
  const models=state.openRouterModels||[];
  if(!models.length)return `<option value="openrouter/free" selected>OpenRouter Free Router (auto)</option>`;
  const hasSelected=models.some(m=>m.id===selected);
  return (hasSelected?'':`<option value="${esc(selected||'openrouter/free')}" selected>${esc(selected||'openrouter/free')} (current)</option>`)+
    models.map(m=>`<option value="${esc(m.id)}" ${m.id===selected?'selected':''}>${esc(m.label||m.id)}${m.reasoning?' · reasoning':''}</option>`).join('');
};
const openRouterModelInfo=id=>(state.openRouterModels||[]).find(m=>m.id===id)||null;
function updateOpenRouterEfforts(modelId, effortId='p_reasoning_effort', selected=''){
  const effort=document.getElementById(effortId); if(!effort)return;
  const model=openRouterModelInfo(modelId);
  let values=model?.reasoning?((model.efforts||[]).map(x=>x.value).filter(Boolean)):[];
  if(model?.reasoning && !model.mandatory && !values.includes('none'))values=['none',...values];
  if(model?.reasoning && !values.length)values=['none','minimal','low','medium','high'];
  const unique=[...new Set(['default',...values])];
  const labels={default:`Default / model decides${model?.default_effort?` (${model.default_effort})`:''}`,none:'Off / fastest',minimal:'Minimal',low:'Low',medium:'Medium',high:'High',xhigh:'Extra high',max:'Maximum'};
  const value=unique.includes(selected)?selected:'default';
  effort.innerHTML=unique.map(v=>`<option value="${esc(v)}" ${v===value?'selected':''}>${esc(labels[v]||v)}</option>`).join('');
  effort.disabled=!!(model?.mandatory&&unique.length<=1);
  effort.title=model?.mandatory?'This model requires reasoning.':'Effort support is read from the current OpenRouter model catalog.';
}
async function loadOpenRouterModels(selectId='p_openrouter_model', effortId='p_reasoning_effort', selected=''){
  const select=document.getElementById(selectId); if(!select)return;
  const current=selected||select.value||'';
  select.disabled=true;
  try{
    const data=await api('/api/ai/openrouter/models');
    if(!data.ok)throw new Error(data.error||'Could not load OpenRouter models');
    state.openRouterModels=data.models||[];
    select.innerHTML=openRouterModelOptions(current);
    select.value=current&&[...select.options].some(o=>o.value===current)?current:(select.options[0]?.value||'openrouter/free');
    updateOpenRouterEfforts(select.value,effortId,selected);
    select.title=data.updated_at?`Catalog refreshed ${new Date(data.updated_at*1000).toLocaleTimeString()}`:'Catalog refreshed';
  }catch(e){
    if(!select.options.length)select.innerHTML=`<option value="${esc(current||'openrouter/free')}" selected>${esc(current||'openrouter/free')} (catalog unavailable)</option>`;
    updateOpenRouterEfforts(select.value,effortId,selected);
    select.title=`Could not refresh model catalog: ${e.message||e}`;
  }finally{select.disabled=false}
}
function bindOpenRouterSelector(selectId='p_openrouter_model', effortId='p_reasoning_effort', textId='p_text_model'){
  const select=document.getElementById(selectId); if(!select)return;
  select.onchange=()=>{const text=document.getElementById(textId);if(text)text.value=select.value;updateOpenRouterEfforts(select.value,effortId)};
}

function addProviderModal(){
  const div=document.createElement('div');
  div.className='modal-backdrop';
  div.innerHTML=`
    <div class="modal" style="width:min(680px,94vw)">
      <div class="modal-head">
        <h2>Add AI Provider</h2>
        <button class="modal-close" aria-label="Close dialog" data-action="removeModal">✕</button>
      </div>
      <div class="modal-body">
         <p style="margin:0 0 10px;font-size:12px;color:var(--muted)">Select a quick template or enter custom OpenAI-compatible API details. Codex uses ChatGPT-managed sign-in.</p>
        <div class="template-chips">
          <div class="template-chip" data-action="fillProviderTemplate" data-action-args="%5B%22gemini_flash%22%5D">⚡ Google Gemini 3.7 Flash</div>
          <div class="template-chip" data-action="fillProviderTemplate" data-action-args="%5B%22opencode%22%5D">✦ OpenCode Free Models</div>
          <div class="template-chip" data-action="fillProviderTemplate" data-action-args="%5B%22groq%22%5D">⚡ Groq</div>
          <div class="template-chip" data-action="fillProviderTemplate" data-action-args="%5B%22openrouter%22%5D">🌐 OpenRouter</div>
           <div class="template-chip" data-action="fillProviderTemplate" data-action-args="%5B%22ollama%22%5D">💻 Ollama (Local)</div>
           <div class="template-chip" data-action="fillProviderTemplate" data-action-args="%5B%22codex_app_server%22%5D">✦ Codex (ChatGPT usage)</div>
        </div>
        <form id="newProviderForm">
          <div class="form-grid">
            <label><span class="field-label">Provider Name</span><input name="name" id="p_name" required placeholder="e.g. Google Gemini 3.7 Flash"></label>
             <label><span class="field-label">Provider Type</span><select name="provider_type" id="p_type"><option value="cloud">Cloud API</option><option value="local">Local Runtime</option><option value="chatgpt">ChatGPT / Codex</option></select></label>
          </div>
          <div class="form-grid">
            <label id="p_custom_model_row"><span class="field-label">Text Model Name / ID</span><input name="text_model" id="p_text_model" list="codexModelChoices" required placeholder="Select a Codex model or enter an ID"><datalist id="codexModelChoices"><option value="codex-default">Codex default</option></datalist></label>
            <label><span class="field-label">Text Base URL (Endpoint)</span><input name="text_base_url" id="p_text_base_url" required placeholder="e.g. https://generativelanguage.googleapis.com/v1beta/openai/"></label>
          </div>
          <div class="form-grid">
            <label id="p_gemini_model_row"><span class="field-label">Gemini Flash model (3.5–3.7)</span><select id="p_gemini_model"><option value="gemini-3.5-flash">Gemini 3.5 Flash</option><option value="gemini-3.6-flash">Gemini 3.6 Flash</option><option value="gemini-3.7-flash" selected>Gemini 3.7 Flash</option></select></label>
            <label id="p_opencode_model_row"><span class="field-label">OpenCode free model <button type="button" class="ghost smallbtn" data-action="loadOpenCodeModels">↻ Refresh</button></span><select id="p_opencode_model">${opencodeModelOptions()}</select><span class="small muted">Live catalog; free models only.</span></label>
            <label id="p_groq_model_row"><span class="field-label">Groq model</span><select id="p_groq_model">${groqModelOptions('llama-3.3-70b-versatile')}</select></label>
            <label id="p_openrouter_model_row"><span class="field-label">OpenRouter free model <button type="button" class="ghost smallbtn" data-action="loadOpenRouterModels">↻ Refresh</button></span><select id="p_openrouter_model">${openRouterModelOptions()}</select><span class="small muted">Live catalog; zero-price text models only.</span></label>
          </div>
          <div class="form-grid">
            <label><span class="field-label">Reasoning level</span><select name="reasoning_effort" id="p_reasoning_effort"><option value="default">Default</option><option value="none">Off / fastest</option><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option></select></label>
          </div>
          <label><span class="field-label">Saved API key</span><select name="api_key_id" id="p_api_key_id">${savedApiKeyOptions()}</select></label>
          <input type="hidden" name="backend" id="p_backend" value="openai_compatible">
          <label><span class="field-label">Description / Notes</span><input name="description" id="p_description" placeholder="e.g. Primary cloud model for OCR and summaries"></label>
          <label class="person-check"><input type="checkbox" name="is_active" id="p_is_active" checked> <b>Activate this provider immediately</b></label>
          <div class="toolbar" style="margin-top:14px;justify-content:flex-end">
            <button type="button" class="secondary" data-action="removeModal">Cancel</button>
            <button class="primary">Save Provider</button>
          </div>
        </form>
      </div>
    </div>
  `;
  document.body.appendChild(div);
  fillProviderTemplate('gemini_flash');
  $('#newProviderForm').onsubmit=async e=>{
    e.preventDefault();
    const fd=new FormData(e.target),o=Object.fromEntries(fd.entries());
    if(o.backend==='google_gemini') o.text_model=$('#p_gemini_model')?.value||o.text_model;
    if(['opencode','opencode_zen'].includes(o.backend)) o.text_model=$('#p_opencode_model')?.value||o.text_model;
    if(o.backend==='groq') o.text_model=$('#p_groq_model')?.value||o.text_model;
    if(o.backend==='openrouter') o.text_model=$('#p_openrouter_model')?.value||o.text_model;
    o.is_active=e.target.is_active.checked;
    try{
      await post('/api/ai/provider',o);
      toast('AI Provider added');
      div.remove();
      await refreshStatus();
      settings();
    }catch(x){err(x)}
  };
}

function fillProviderTemplate(type){
  const name=$('#p_name'),pType=$('#p_type'),tModel=$('#p_text_model'),tUrl=$('#p_text_base_url'),backend=$('#p_backend'),geminiModel=$('#p_gemini_model'),groqModel=$('#p_groq_model'),desc=$('#p_description');
  if(!name)return;
  const geminiRow=$('#p_gemini_model_row');
  if(geminiRow) geminiRow.style.display=type==='gemini_flash'?'':'none';
  const opencodeRow=$('#p_opencode_model_row');
  if(opencodeRow) opencodeRow.style.display=type==='opencode'?'':'none';
  const groqRow=$('#p_groq_model_row');
  if(groqRow) groqRow.style.display=type==='groq'?'':'none';
  const openRouterRow=$('#p_openrouter_model_row');
  if(openRouterRow) openRouterRow.style.display=type==='openrouter'?'':'none';
  const customModelRow=$('#p_custom_model_row');
  if(customModelRow) customModelRow.style.display=['gemini_flash','opencode','groq','openrouter'].includes(type)?'none':'';
  if(type==='gemini_flash'){
    name.value='Google Gemini 3.7 Flash';
    pType.value='cloud';
    tModel.value='gemini-3.7-flash';
    tUrl.value='https://generativelanguage.googleapis.com/v1beta/openai/';
    backend.value='google_gemini';
    if(geminiModel) geminiModel.value='gemini-3.7-flash';
    desc.value='Google flagship multimodal model with native handwriting OCR, structured extraction, and 1M context.';
  }else if(type==='groq'){
    const model=groqModelInfo(groqModel?.value||'llama-3.3-70b-versatile');
    name.value='Groq';
    pType.value='cloud';
    tModel.value=model.id;
    tUrl.value='https://api.groq.com/openai/v1';
    backend.value='groq';
    if(groqModel) groqModel.value=model.id;
    desc.value='Select a fast Groq model for cloud-based reasoning and clinician briefs.';
  }else if(type==='opencode'){
    const model=opencodeModelInfo($('#p_opencode_model')?.value);
    name.value='OpenCode · Free Models';
    pType.value='cloud';
    tModel.value=model.id;
    tUrl.value=OPENCODE_BASE_URL;
    backend.value='opencode_zen';
    if($('#p_opencode_model')) $('#p_opencode_model').value=model.id;
    desc.value='OpenCode Zen free chat models through its OpenAI-compatible gateway. Availability and rate limits are controlled by OpenCode.';
    bindOpenCodeSelector();
    loadOpenCodeModels('p_opencode_model',model.id);
  }else if(type==='openrouter'){
    const model=openRouterModelInfo($('#p_openrouter_model')?.value)||{id:'openrouter/free'};
    name.value='OpenRouter · Free Models';
    pType.value='cloud';
    tModel.value=model.id;
    tUrl.value=OPENROUTER_BASE_URL;
    backend.value='openrouter';
    desc.value='Live list of OpenRouter models with zero prompt and completion pricing. Availability and rate limits may change.';
    bindOpenRouterSelector();
    loadOpenRouterModels('p_openrouter_model','p_reasoning_effort',model.id);
  }else if(type==='ollama'){
    name.value='Ollama Local (qwen2.5)';
    pType.value='local';
    tModel.value='qwen2.5:latest';
    tUrl.value='http://127.0.0.1:11434/v1';
    backend.value='openai_compatible';
    desc.value='Local Ollama server running on localhost:11434.';
  }else if(type==='codex_app_server'){
    name.value='Codex · ChatGPT usage';
    pType.value='chatgpt';
    tModel.value='codex-default';
    tUrl.value='codex://app-server';
    backend.value='codex_app_server';
    const effort=$('#p_reasoning_effort');
    if(effort) effort.value='low';
    desc.value='Supported Codex App Server bridge using ChatGPT-managed sign-in and rate limits. The app invokes codex app-server locally; install Codex CLI or set FHH_CODEX_COMMAND.';
    loadCodexModelChoices();
  }
}

function editProviderModal(pid){
  const p=(state.providers||[]).find(x=>x.id===pid);
  if(!p)return;
  const div=document.createElement('div');
  div.className='modal-backdrop';
  div.innerHTML=`
    <div class="modal" style="width:min(680px,94vw)">
      <div class="modal-head">
        <h2>Edit Provider: ${esc(p.name)}</h2>
        <button class="modal-close" aria-label="Close dialog" data-action="removeModal">✕</button>
      </div>
      <div class="modal-body">
        <form id="editProviderForm">
          <div class="form-grid">
            <label><span class="field-label">Provider Name</span><input name="name" value="${esc(p.name)}" required></label>
             <label><span class="field-label">Provider Type</span><select name="provider_type"><option value="cloud" ${p.provider_type==='cloud'?'selected':''}>Cloud API</option><option value="local" ${p.provider_type==='local'?'selected':''}>Local Runtime</option><option value="chatgpt" ${p.provider_type==='chatgpt'?'selected':''}>ChatGPT / Codex</option></select></label>
          </div>
          <div class="form-grid">
            <label id="edit_p_custom_model_row"><span class="field-label">Text Model Name / ID</span><input name="text_model" id="edit_p_text_model" list="codexModelChoicesEdit" value="${esc(p.text_model)}" required><datalist id="codexModelChoicesEdit"><option value="codex-default">Codex default</option></datalist></label>
            <label><span class="field-label">Text Base URL (Endpoint)</span><input name="text_base_url" value="${esc(p.text_base_url)}" required></label>
          </div>
          <div class="form-grid">
            <label id="edit_p_gemini_model_row"><span class="field-label">Gemini Flash model (3.5–3.7)</span><select id="edit_p_gemini_model"><option value="gemini-3.5-flash" ${p.text_model==='gemini-3.5-flash'?'selected':''}>Gemini 3.5 Flash</option><option value="gemini-3.6-flash" ${p.text_model==='gemini-3.6-flash'?'selected':''}>Gemini 3.6 Flash</option><option value="gemini-3.7-flash" ${p.text_model==='gemini-3.7-flash'?'selected':''}>Gemini 3.7 Flash</option></select></label>
            <label id="edit_p_opencode_model_row"><span class="field-label">OpenCode free model <button type="button" class="ghost smallbtn" data-action="loadOpenCodeModels" data-action-args="%5B%22edit_p_opencode_model%22%5D">↻ Refresh</button></span><select id="edit_p_opencode_model">${opencodeModelOptions(p.text_model)}</select><span class="small muted">Live catalog; free models only.</span></label>
            <label id="edit_p_groq_model_row"><span class="field-label">Groq model</span><select id="edit_p_groq_model">${groqModelOptions(p.text_model)}</select></label>
            <label id="edit_p_openrouter_model_row"><span class="field-label">OpenRouter free model <button type="button" class="ghost smallbtn" data-action="loadOpenRouterModels" data-action-args="%5B%22edit_p_openrouter_model%22%2C%22edit_p_reasoning_effort%22%5D">↻ Refresh</button></span><select id="edit_p_openrouter_model">${openRouterModelOptions(p.text_model)}</select><span class="small muted">Live catalog; zero-price text models only.</span></label>
          </div>
          <div class="form-grid">
            <label><span class="field-label">Reasoning level</span><select name="reasoning_effort" id="edit_p_reasoning_effort"><option value="default" ${(!p.reasoning_effort||p.reasoning_effort==='default')?'selected':''}>Default</option><option value="none" ${p.reasoning_effort==='none'?'selected':''}>Off / fastest</option><option value="low" ${p.reasoning_effort==='low'?'selected':''}>Low</option><option value="medium" ${p.reasoning_effort==='medium'?'selected':''}>Medium</option><option value="high" ${p.reasoning_effort==='high'?'selected':''}>High</option></select></label>
          </div>
          <label><span class="field-label">Saved API key</span><select name="api_key_id">${savedApiKeyOptions(p.api_key_id||'')}</select></label>
          <input type="hidden" name="backend" value="${esc(p.backend||'openai_compatible')}">
          <label><span class="field-label">Description / Notes</span><input name="description" value="${esc(p.description||'')}"></label>
          <div class="toolbar" style="margin-top:14px;justify-content:flex-end">
            <button type="button" class="secondary" data-action="removeModal">Cancel</button>
            <button class="primary">Update Provider</button>
          </div>
        </form>
      </div>
    </div>
  `;
  document.body.appendChild(div);
  const editGeminiRow=$('#edit_p_gemini_model_row');
  if(editGeminiRow) editGeminiRow.style.display=p.backend==='google_gemini'?'':'none';
  const editOpenCodeRow=$('#edit_p_opencode_model_row');
  if(editOpenCodeRow) editOpenCodeRow.style.display=['opencode','opencode_zen'].includes(p.backend)?'':'none';
  const editGroqRow=$('#edit_p_groq_model_row');
  if(editGroqRow) editGroqRow.style.display=p.backend==='groq'?'':'none';
  const editOpenRouterRow=$('#edit_p_openrouter_model_row');
  if(editOpenRouterRow) editOpenRouterRow.style.display=p.backend==='openrouter'?'':'none';
  const editCustomModelRow=$('#edit_p_custom_model_row');
  if(editCustomModelRow) editCustomModelRow.style.display=['google_gemini','opencode','opencode_zen','groq','openrouter'].includes(p.backend)?'none':'';
  if(p.backend==='codex_app_server') loadCodexModelChoices('codexModelChoicesEdit');
  if(['opencode','opencode_zen'].includes(p.backend)){
    bindOpenCodeSelector('edit_p_opencode_model','edit_p_text_model');
    loadOpenCodeModels('edit_p_opencode_model',p.text_model);
  }
  if(p.backend==='openrouter'){
    bindOpenRouterSelector('edit_p_openrouter_model','edit_p_reasoning_effort','edit_p_text_model');
    loadOpenRouterModels('edit_p_openrouter_model','edit_p_reasoning_effort',p.text_model);
  }
  $('#editProviderForm').onsubmit=async e=>{
    e.preventDefault();
    const fd=new FormData(e.target),o=Object.fromEntries(fd.entries());
    if(p.backend==='google_gemini') o.text_model=$('#edit_p_gemini_model')?.value||o.text_model;
    if(['opencode','opencode_zen'].includes(p.backend)) o.text_model=$('#edit_p_opencode_model')?.value||o.text_model;
    if(p.backend==='groq') o.text_model=$('#edit_p_groq_model')?.value||o.text_model;
    if(p.backend==='openrouter') o.text_model=$('#edit_p_openrouter_model')?.value||o.text_model;
    try{
      await post(`/api/ai/provider/${pid}/edit`,o);
      toast('Provider updated');
      div.remove();
      await refreshStatus();
      settings();
    }catch(x){err(x)}
  };
}

async function loadCodexModelChoices(listId='codexModelChoices'){
  const list=document.getElementById(listId);
  if(!list)return;
  try{
    const data=await api('/api/ai/codex/models');
    if(!data.ok)return;
    (data.models||[]).forEach(m=>{
      const option=document.createElement('option');
      option.value=m.id;
      option.label=`${m.label||m.id}${m.default_effort?` · default ${m.default_effort}`:''}`;
      option.title=m.description||'';
      list.appendChild(option);
    });
  }catch(e){ console.debug('Codex model catalog unavailable',e); }
}

async function activateProvider(pid){
  try{
    const r=await post(`/api/ai/provider/${pid}/activate`,{});
    toast(`Activated: ${r.provider?.name||'AI Provider'}`);
    await refreshStatus();
    settings();
  }catch(e){err(e)}
}

async function deleteProvider(pid){
  if(!confirm('Are you sure you want to delete this AI provider?'))return;
  try{
    await post(`/api/ai/provider/${pid}/delete`,{});
    toast('Provider removed');
    await refreshStatus();
    settings();
  }catch(e){err(e)}
}

async function testProvider(pid,btn,kind='text'){
  await busy(btn,async()=>{
    try{
      toast(`Testing ${kind} connection for provider…`,3000);
      const r=await post(`/api/ai/provider/${pid}/test`,{kind});
      if(r.ok){
        const selected=r.model?` · ${r.model} · effort ${r.reasoning_effort||'default'}`:'';
        toast(`Ready in ${r.seconds}s · ${r.response}${selected}`,4500);
      }
      else throw new Error(r.error);
    }catch(e){err(e)}
  },'Testing…');
}
/* Vault Backup & Safe Restore Flow */

async function makeBackup(btn){
  const doBackup = async () => {
    try {
      toast('Generating single-scheme atomic backup…', 3500);
      const res = await post('/api/backup', {});
      if (!res.ok) throw new Error(res.error || 'Failed to create backup');
      toast(`✓ Backup created: ${res.name} (${res.size_mb} MB)`, 4500);
      await refreshStatus();
      await settings();
    } catch(e) {
      err(e);
    }
  };
  if (btn) await busy(btn, doBackup, 'Creating backup…');
  else await doBackup();
}

function downloadBackup(filename){
  const a = document.createElement('a');
  a.href = `/api/backup/download?file=${encodeURIComponent(filename)}`;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  toast(`Downloading ${filename}…`);
}

async function inspectBackupModal(filename){
  modal('Inspect Backup Archive', `<div class="loading">Reading manifest & verifying archive integrity…</div>`);
  try {
    const res = await post('/api/backup/inspect', {filename});
    if (!res.ok) throw new Error(res.error || 'Failed to inspect backup');

    const bSummary = res.backup_summary || {};
    const lSummary = res.live_summary || {};
    const lCounts = lSummary.counts || {};
    const hasWarnings = res.warnings && res.warnings.length > 0;
    const isVerified = res.integrity_check === 'ok' && res.checksums_valid;

    const alertHTML = isVerified
      ? `<div class="verify-alert success"><div><b>✓ Verified Intact:</b> SQLite database structure is valid and SHA-256 manifest matches.</div></div>`
      : `<div class="verify-alert ${res.integrity_check==='ok'?'warning':'danger'}"><div><b>${res.integrity_check==='ok'?'⚠ Archive Warnings':'✕ Integrity Issue'}:</b><br>${esc(res.warnings.join(', ') || res.integrity_check)}</div></div>`;

    const html = `
      <div style="margin-bottom:12px">
        <div style="font-size:15px;font-weight:700;color:var(--ink)">${esc(res.filename)}</div>
        <div class="small muted">Created: ${esc(res.created_at)} · App Version: ${esc(res.app_version || '2.0')} · Size: ${res.size_mb} MB</div>
      </div>

      ${alertHTML}

      <div class="backup-comparison-grid">
        <div class="backup-comparison-col">
          <div class="backup-comparison-head">
            <span>● Live Current Vault</span>
          </div>
          <div class="comparison-item"><span>Patients:</span> <b>${lCounts.persons ?? '—'}</b></div>
          <div class="comparison-item"><span>Documents:</span> <b>${lCounts.documents ?? '—'}</b></div>
          <div class="comparison-item"><span>Medications:</span> <b>${lCounts.medications ?? '—'}</b></div>
          <div class="comparison-item"><span>Tests / Labs:</span> <b>${lCounts.tests ?? '—'}</b></div>
          <div class="comparison-item"><span>Conditions:</span> <b>${lCounts.conditions ?? '—'}</b></div>
          <div class="comparison-item"><span>Visits:</span> <b>${lCounts.visits ?? '—'}</b></div>
          <div class="comparison-item"><span>Medical Files:</span> <b>${lSummary.medical_files_count ?? '—'}</b></div>
          <div class="comparison-item"><span>DB Size:</span> <b>${lSummary.db_size_mb ?? '—'} MB</b></div>
        </div>

        <div class="backup-comparison-col backup-col">
          <div class="backup-comparison-head">
            <span>📦 Backup Archive</span>
            <span class="backup-pill ${res.has_manifest?'verified':'legacy'}">${res.has_manifest?'Scheme 2.0':'Legacy'}</span>
          </div>
          <div class="comparison-item"><span>Patients:</span> <b>${bSummary.persons_count ?? '—'}</b></div>
          <div class="comparison-item"><span>Documents:</span> <b>${bSummary.documents_count ?? '—'}</b></div>
          <div class="comparison-item"><span>Medications:</span> <b>${bSummary.medications_count ?? '—'}</b></div>
          <div class="comparison-item"><span>Tests / Labs:</span> <b>${bSummary.tests_count ?? '—'}</b></div>
          <div class="comparison-item"><span>Conditions:</span> <b>${bSummary.conditions_count ?? '—'}</b></div>
          <div class="comparison-item"><span>Visits:</span> <b>${bSummary.visits_count ?? '—'}</b></div>
          <div class="comparison-item"><span>Medical Files:</span> <b>${bSummary.medical_files_count ?? '—'}</b></div>
          <div class="comparison-item"><span>DB Size:</span> <b>${bSummary.db_size_mb ?? '—'} MB</b></div>
        </div>
      </div>

      <div class="notice">
        <b>🛡 Automatic Safety Rollback Guarantee:</b> Before this backup is restored, the system will automatically create a timestamped rollback snapshot of your live vault. You can safely revert at any time.
      </div>

      <div class="toolbar" style="margin-top:16px;justify-content:space-between">
        <button class="secondary" ${actionAttrs('downloadBackup',[res.filename], 'click')}>📥 Download Zip</button>
        <div style="display:flex;gap:8px">
          <button class="secondary" data-action="closeModal">Close</button>
          <button class="primary" ${actionAttrs('confirmRestoreBackup',[res.filename], 'click')}>↺ Restore This Backup</button>
        </div>
      </div>
    `;

    modal(`Inspect Backup: ${res.filename}`, html);
  } catch(e) {
    modal('Inspect Backup', `<div class="notice danger"><b>Could not inspect backup:</b><div>${esc(e.message||e)}</div></div><div class="toolbar" style="justify-content:flex-end"><button class="secondary" data-action="closeModal">Close</button></div>`);
  }
}

async function verifyBackupAction(filename, btn){
  const doVerify = async () => {
    try {
      const res = await post('/api/backup/verify', {filename});
      if (res.valid) {
        toast(`✓ Archive verified intact: ${res.files_checked} files & database checksums match!`, 4500);
      } else {
        const issues = res.issues && res.issues.length ? res.issues.join('\n• ') : 'Integrity issue detected';
        modal('Backup Integrity Check Failed', `
          <div class="notice danger">
            <b>Integrity Issues Detected:</b>
            <div style="margin-top:6px">• ${esc(issues)}</div>
          </div>
          <div class="toolbar" style="justify-content:flex-end;margin-top:12px">
            <button class="secondary" data-action="closeModal">Close</button>
          </div>
        `);
      }
    } catch(e) {
      err(e);
    }
  };
  if (btn) await busy(btn, doVerify, 'Verifying…');
  else await doVerify();
}

async function confirmRestoreBackup(filename){
  modal('Confirm Safe Vault Restore', `
    <div style="margin-bottom:14px">
      <div style="font-size:16px;font-weight:750;color:var(--ink)">Restore Vault from: ${esc(filename)}</div>
      <p style="color:var(--muted);font-size:13px;margin:6px 0 12px">
        Restoring will replace the current active records and medical files with the contents of this backup archive.
      </p>
    </div>

    <div class="notice">
      <b>🛡 Safety Rollback Snapshot:</b> An automatic snapshot (<code>pre_restore_backup_...</code>) of your current live data will be created first. No data will be permanently overwritten without a safety copy.
    </div>

    <div class="toolbar" style="margin-top:18px;justify-content:flex-end">
      <button class="secondary" data-action="closeModal">Cancel</button>
      <button class="primary" id="confirmRestoreBtn" ${actionAttrs('executeSafeRestore',[filename], 'click')} style="background:var(--accent);border-color:var(--accent);font-weight:700">
        ↺ Confirm & Restore Vault
      </button>
    </div>
  `);
}

async function executeSafeRestore(filename, btn){
  await busy(btn, async () => {
    try {
      toast('Creating safety rollback snapshot and restoring vault…', 6000);
      const res = await post('/api/backup/restore', {filename});
      if (!res.ok) throw new Error(res.error || 'Failed to restore vault');
      
      closeModal();
      modal('Vault Restored Successfully', `
        <div style="text-align:center;padding:10px 0">
          <div style="font-size:36px;margin-bottom:8px">✓</div>
          <h2 style="margin:0 0 6px;font-size:20px;color:var(--ok)">Vault Restored Successfully</h2>
          <p style="color:var(--muted);font-size:13px;margin:0 0 16px">Your health records, documents, and medical files have been safely restored.</p>
        </div>
        <div class="backup-stat-box" style="margin-bottom:12px">
          <div class="small"><b>Restored from:</b> <code>${esc(res.restored_from)}</code></div>
          ${res.safety_snapshot ? `<div class="small" style="margin-top:5px"><b>Rollback snapshot created:</b> <code>${esc(res.safety_snapshot)}</code></div>` : ''}
          <div class="small" style="margin-top:5px"><b>Medical files restored:</b> ${res.restored_medical_files_count || 0}</div>
        </div>
        <div class="toolbar" style="justify-content:center;margin-top:16px">
          <button class="primary" data-action="closeRefreshSettings">Done</button>
        </div>
      `);
      await refreshPeople();
      await refreshStatus();
    } catch(e) {
      err(e);
    }
  }, 'Restoring vault…');
}

async function deleteBackupAction(filename){
  if (!confirm(`Are you sure you want to delete backup archive "${filename}"? This action cannot be undone.`)) return;
  try {
    await post('/api/backup/delete', {filename});
    toast('Backup archive deleted');
    await settings();
  } catch(e) {
    err(e);
  }
}

async function handleBackupUpload(input){
  const file = input.files?.[0];
  if (!file) return;
  const formData = new FormData();
  formData.append('file', file);
  try {
    toast(`Uploading and inspecting "${file.name}"…`, 4000);
    const r = await fetch('/api/backup/upload', {method: 'POST', body: formData});
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || 'Upload failed');
    input.value = '';
    toast('Backup archive imported successfully');
    await settings();
    inspectBackupModal(d.file);
  } catch(e) {
    err(e);
    input.value = '';
  }
}

async function handleBackupDrop(e){
  e.preventDefault();
  const zone = $('#backupDropZone');
  if (zone) zone.style.borderColor = '';
  const file = e.dataTransfer?.files?.[0];
  if (!file) return;
  const formData = new FormData();
  formData.append('file', file);
  try {
    toast(`Uploading and inspecting "${file.name}"…`, 4000);
    const r = await fetch('/api/backup/upload', {method: 'POST', body: formData});
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || 'Upload failed');
    toast('Backup archive imported successfully');
    await settings();
    inspectBackupModal(d.file);
  } catch(errObj) {
    err(errObj);
  }
}

/* =========================================================
   Cloud Folder Mirror Hub
   ========================================================= */

function onMirrorPathChange(input){
  // enable save button if value changed
  const btn = document.getElementById('mirrorSavePathBtn');
  if(btn) btn.classList.add('primary');
}

async function saveMirrorPath(){
  const input = document.getElementById('mirrorPathInput');
  if(!input) return;
  const path = input.value.trim();
  if(!path){ toast('Please enter a folder path first.', 3500); return; }
  const btn = document.getElementById('mirrorSavePathBtn');
  const run = async () => {
    const autoSync = document.getElementById('mirrorAutoSyncToggle')?.checked || false;
    const res = await post('/api/mirror/configure', { path, auto_sync: autoSync });
    if(!res.ok) throw new Error(res.error || 'Failed to save mirror path');
    toast(`✓ Mirror folder saved: ${path}`, 4000);
    await settings();
  };
  if(btn) await busy(btn, run, 'Saving…');
  else await run();
}

async function toggleAutoSync(checkbox){
  const autoSync = checkbox.checked;
  const path = document.getElementById('mirrorPathInput')?.value.trim() || state.mirror?.path || '';
  try {
    const res = await post('/api/mirror/configure', { path, auto_sync: autoSync });
    if(!res.ok) throw new Error(res.error || 'Failed to update auto-sync setting');
    toast(autoSync ? '⚡ Auto-sync enabled — mirror will update automatically after changes.' : 'Auto-sync disabled.', 3500);
  } catch(e) {
    checkbox.checked = !autoSync; // revert on failure
    err(e);
  }
}

async function syncMirrorAction(btn, force = false){
  const run = async () => {
    const res = await post('/api/mirror/sync', { force });
    if(!res.ok){
      if(res.regression_warning){
        modal('⚠️ Anti-Wipe Guard Triggered',
          `<div class="notice warning" style="margin-bottom:16px">
            <b>The mirror has significantly more data than your current live vault.</b>
            <div style="margin-top:8px">This safety guard prevents accidentally overwriting a rich backup copy with an empty or corrupted live state.</div>
            <div style="margin-top:8px"><b>Details:</b> ${esc(res.error || '')}</div>
          </div>
          <p>Only proceed if you are sure your live vault data is correct and you want to overwrite the mirror.</p>
          <div class="toolbar" style="margin-top:16px">
            <button class="ghost" data-action="closeModal">Cancel — Keep Mirror Safe</button>
            <button class="primary" style="background:var(--danger)" data-action="closeForceSync">Force Sync Anyway</button>
          </div>`
        );
        return;
      }
      throw new Error(res.error || 'Sync failed');
    }
    const stats = res.stats || {};
    toast(`☁ Mirror synced — ${stats.files_copied||0} file(s) updated · DB backed up`, 4500);
    await settings();
  };
  if(btn) await busy(btn, run, 'Syncing…');
  else await run();
}


async function inspectMirrorModal(revisionFile){
  modal('🔍 Inspect Cloud Mirror', `<div class="loading">Reading mirror state and comparing with live vault…</div>`);
  try {
    const res = await post('/api/mirror/inspect', revisionFile ? { revision_file: revisionFile } : {});
    if(!res.ok) throw new Error(res.error || 'Failed to inspect mirror');
    // Backend returns: res.live_summary (live vault), res.backup_summary (mirror DB), res.created_at
    const liveCounts = (res.live_summary || {}).counts || {};
    const mirrorSum  = res.backup_summary || {};
    const rev = revisionFile ? ` — Revision: ${esc(revisionFile)}` : ' — Current';
    const html = `
      <div class="backup-comparison-grid">
        <div class="backup-comparison-col">
          <div class="backup-comparison-head">
            <span>📱 Live Vault</span>
            <span class="backup-pill verified">Current</span>
          </div>
          <div class="backup-comparison-item"><b>Patients:</b> ${liveCounts.persons||0}</div>
          <div class="backup-comparison-item"><b>Documents:</b> ${liveCounts.documents||0}</div>
          <div class="backup-comparison-item"><b>Medical Files:</b> ${(res.live_summary||{}).medical_files_count||0}</div>
          <div class="backup-comparison-item"><b>DB Size:</b> ${(res.live_summary||{}).db_size_mb||'?'} MB</div>
        </div>
        <div class="backup-comparison-col backup-col">
          <div class="backup-comparison-head">
            <span>☁ Mirror${rev}</span>
            <span class="backup-pill verified">Folder Mirror</span>
          </div>
          <div class="backup-comparison-item"><b>Patients:</b> ${mirrorSum.persons_count||0}</div>
          <div class="backup-comparison-item"><b>Documents:</b> ${mirrorSum.documents_count||0}</div>
          <div class="backup-comparison-item"><b>Medical Files:</b> ${mirrorSum.medical_files_count||0}</div>
          <div class="backup-comparison-item"><b>DB Size:</b> ${mirrorSum.db_size_mb||'?'} MB</div>
          <div class="backup-comparison-item"><b>Snapshot Date:</b> ${esc(res.created_at||'Unknown')}</div>
        </div>
      </div>
      <div class="notice info" style="margin-top:16px">
        <b>🔒 Automatic Safety Rollback Guarantee:</b> Before restoring, the system creates a pre-restore snapshot of your current live vault.
      </div>
      <div class="toolbar" style="margin-top:16px">
        <button class="ghost" data-action="closeModal">Close</button>
        <button class="primary" ${actionAttrs('closeConfirmMirror',[revisionFile], 'click')}>↺ Restore This Mirror</button>
      </div>
    `;
    modal(`🔍 Mirror Inspection${rev}`, html);
  } catch(e) {
    modal('Inspect Mirror', `<div class="notice danger"><b>Could not inspect mirror:</b><div>${esc(e.message)}</div></div>`);
  }
}


async function confirmMirrorRestore(revisionFile){
  const label = revisionFile ? `revision <code>${esc(revisionFile)}</code>` : 'current mirror snapshot';
  modal('↺ Restore from Cloud Mirror',
    `<div class="notice warning" style="margin-bottom:16px">
      <b>You are about to restore from ${label}.</b>
      <div style="margin-top:8px">This will replace your current live vault database. Your medical files in the mirror will be copied back to the live vault.</div>
    </div>
    <div class="notice info" style="margin-bottom:16px">
      <b>🔒 Safety Rollback Snapshot:</b> An automatic snapshot of your current live vault will be created before restore begins, so you can always revert.
    </div>
    <div class="toolbar" style="margin-top:16px">
      <button class="ghost" data-action="closeModal">Cancel</button>
      <button class="primary" style="background:var(--danger)" id="mirrorRestoreConfirmBtn" ${actionAttrs('executeMirrorRestore',[revisionFile], 'click')}>↺ Confirm Restore</button>
    </div>`
  );
}

async function executeMirrorRestore(revisionFile, btn){
  const run = async () => {
    const payload = revisionFile ? { revision_file: revisionFile } : {};
    const res = await post('/api/mirror/restore', payload);
    if(!res.ok) throw new Error(res.error || 'Restore failed');
    toast(`✓ Vault restored from mirror. Safety snapshot: ${res.snapshot||'created'}`, 5000);
    closeModal();
    await settings();
  };
  if(btn) await busy(btn, run, 'Restoring…');
  else await run();
}

(async()=>{try{const frag=decodeURIComponent(location.hash.slice(1));const pipe=frag.indexOf('|');FHH_CAPABILITY=pipe>=0?frag.slice(0,pipe):frag;const bootView=pipe>=0?frag.slice(pipe+1):'';if(FHH_CAPABILITY){const boot=await fetch('/api/auth/bootstrap',{method:'POST',headers:{'X-FHH-Token':FHH_CAPABILITY}});if(!boot.ok)throw new Error('Authentication bootstrap failed');history.replaceState(null,'',location.pathname+location.search);FHH_CAPABILITY=''}await init();if(bootView==='inbox:hub'){await route('inbox');activateInboxTab('hub')}else if(bootView){await route(bootView)}}catch(e){FHH_CAPABILITY='';$('#main').innerHTML=`<div class="notice danger"><b>Startup error</b><div>${esc(e.message)}</div></div>`}})();
