function aiReadiness(status=state.status||{}){
  const ready=Boolean(status.ai_ready);
  let label='AI setup needed',badgeClass='needs_confirmation';
  if(ready&&status.ai_codex){label=`${status.active_provider_name||'Codex'} · ChatGPT`;badgeClass='review_ready'}
  else if(ready&&status.ai_antigravity){label=`${status.active_provider_name||'Antigravity CLI'} · Ready`;badgeClass='review_ready'}
  else if(ready&&status.ai_cloud){label=`${status.active_provider_name||'Cloud provider'} · Ready`;badgeClass='user_verified'}
  else if(ready&&status.text_server_running){label=`${status.active_provider_name||'Local model'} · Ready`;badgeClass='active'}
  else if(ready){label=`${status.active_provider_name||'Local model'} · Starts on demand`;badgeClass='documented'}
  return {ready,label,badgeClass,reason:status.ai_readiness_reason||'Configure an AI provider in Settings.'};
}

function providerAuthenticationHTML(provider){
  if(provider.backend==='codex_app_server')return '<span style="color:var(--ok)">ChatGPT sign-in / plan limits</span>';
  if(provider.backend==='antigravity_cli')return '<span style="color:var(--ok)">Antigravity CLI sign-in / plan limits</span>';
  if(provider.api_key_configured)return `<span style="color:var(--ok)">●●●●●●●● (${esc(provider.api_key_name||'Saved key')})</span>`;
  if(provider.provider_type==='local')return '<span style="color:var(--muted)">Keyless local runtime</span>';
  if(provider.backend==='opencode')return '<span style="color:var(--muted)">API key optional for Console/free models</span>';
  return '<span style="color:var(--danger)">Missing saved API key</span>';
}

function toggleAIControls(button){
  const layout=$('.ai-layout');
  if(!layout)return;
  const open=layout.classList.toggle('controls-open');
  if(button)button.setAttribute('aria-expanded',String(open));
}
