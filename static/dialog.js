let activeDialogRestoreTarget=null;

function dialogFocusable(dialog){
  return [...dialog.querySelectorAll('button,[href],input,select,textarea,[tabindex]:not([tabindex="-1"])')]
    .filter(el=>!el.disabled&&!el.hidden&&el.getAttribute('aria-hidden')!=='true'&&el.offsetParent!==null);
}

function closeModal(){
  const root=$('#modalRoot');
  if(!root||!root.firstElementChild)return;
  root.innerHTML='';
  document.removeEventListener('keydown',handleDialogKeydown,true);
  const restore=activeDialogRestoreTarget;
  activeDialogRestoreTarget=null;
  if(restore&&document.contains(restore)&&typeof restore.focus==='function')restore.focus({preventScroll:true});
}

function handleDialogKeydown(event){
  const dialog=$('#modalRoot .modal[role="dialog"]');
  if(!dialog)return;
  if(event.key==='Escape'){
    event.preventDefault();
    event.stopPropagation();
    closeModal();
    return;
  }
  if(event.key!=='Tab')return;
  const focusable=dialogFocusable(dialog);
  if(!focusable.length){
    event.preventDefault();
    dialog.focus();
    return;
  }
  const first=focusable[0],last=focusable[focusable.length-1];
  if(event.shiftKey&&document.activeElement===first){event.preventDefault();last.focus()}
  else if(!event.shiftKey&&document.activeElement===last){event.preventDefault();first.focus()}
}

function modal(title,html,options={}){
  const root=$('#modalRoot');
  if(!root)return;
  if(!root.firstElementChild)activeDialogRestoreTarget=document.activeElement;
  const titleId=`dialog-title-${Math.random().toString(36).slice(2,9)}`;
  root.innerHTML=`<div class="modal-backdrop" data-action="closeBackdrop" data-action-self><div class="modal" role="dialog" aria-modal="true" aria-labelledby="${titleId}" tabindex="-1"><div class="modal-head"><h2 id="${titleId}">${esc(title)}</h2><button class="modal-close" aria-label="Close dialog" data-action="closeModal">×</button></div><div class="modal-body">${html}</div></div></div>`;
  document.removeEventListener('keydown',handleDialogKeydown,true);
  document.addEventListener('keydown',handleDialogKeydown,true);
  requestAnimationFrame(()=>{
    const dialog=root.querySelector('.modal');
    if(!dialog)return;
    const preferred=options.initialFocus?dialog.querySelector(options.initialFocus):null;
    const firstBodyControl=dialog.querySelector('.modal-body input:not([type="hidden"]),.modal-body select,.modal-body textarea,.modal-body button:not([disabled]),.modal-body [href]');
    (preferred||firstBodyControl||dialog.querySelector('.modal-close')||dialog).focus({preventScroll:true});
  });
}
