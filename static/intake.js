function intakePersonFieldHTML(){
  const hasPeople=(state.people||[]).length>0;
  return `<div class="intake-person-field"><label><span class="field-label">Person</span><select name="person_id" required><option value="" ${hasPeople?'':'selected'} disabled>${hasPeople?'Choose a person':'Add a person first'}</option>${personOptions()}</select></label><button type="button" class="secondary smallbtn intake-add-person" data-action="openIntakePersonModal">＋ Add person</button></div>`;
}

function intakeCompanionHTML(){
  return `<details class="companion-details"><summary><span><b>Add a transcription</b><small>Optional · useful for difficult handwriting</small></span><span aria-hidden="true">＋</span></summary><div class="companion-box"><div class="small muted companion-intro">A transcription supports extraction but never replaces the original document.</div><textarea name="companion_text" placeholder="Paste a literal transcription here, or attach a .txt/.md file below."></textarea><div class="form-grid"><label><span class="field-label">Or upload text file</span><input type="file" name="companion_file" accept=".txt,.md,.json"></label><label><span class="field-label">Text type</span><select name="companion_kind"><option value="literal_transcription">Literal transcription</option><option value="interpreted_transcription">Interpreted transcription</option><option value="structured_extraction">Structured extraction</option><option value="clinic_transcription">Clinic-provided transcription</option></select></label></div><div class="form-grid"><label><span class="field-label">Origin</span><select name="companion_origin"><option value="manual">Manual / personally checked</option><option value="external_ai">External frontier AI</option><option value="ocr_software">Other OCR software</option><option value="clinic">Clinic/provider</option><option value="other">Other</option></select></label><label><span class="field-label">Provider/model (optional)</span><input name="provider_model" placeholder="e.g. model name, or leave blank"></label></div></div></details>`;
}

function intakeWorkflowGuideHTML(){
  return `<div class="card inbox-guide-card"><h2>What happens next</h2><div class="intake-status-list"><div><span class="badge active">Automatically saved</span><p>High-confidence facts with a matched person and strong document evidence can be saved directly to the health record.</p></div><div><span class="badge needs_confirmation">Needs review</span><p>Uncertain names, conflicts, incomplete pages, and lower-confidence facts stay in review.</p></div><div><span class="badge user_asserted">Reviewed by you</span><p>Anything you accept or correct is recorded with its source and audit history.</p></div></div><div class="small muted">The original document always remains the primary source.</div></div>`;
}

function openIntakePersonModal(){
  modal('Add a person',`<form id="intakePersonForm"><label><span class="field-label">Name</span><input name="name" required autocomplete="name"></label><label><span class="field-label">Relationship label</span><input name="relation" placeholder="Self, Father, Mother…" required></label><div class="toolbar" style="justify-content:flex-end"><button type="button" class="secondary" data-action="closeModal">Cancel</button><button class="primary">Add person</button></div></form>`,{initialFocus:'#intakePersonForm input[name="name"]'});
  const form=$('#intakePersonForm');
  if(!form)return;
  form.onsubmit=async event=>{
    event.preventDefault();
    const btn=form.querySelector('button.primary');
    try{
      const created=await busy(btn,()=>post('/api/person',Object.fromEntries(new FormData(form).entries())),'Adding…');
      await refreshPeople();
      closeModal();
      const select=$('#uploadForm [name=person_id]');
      if(select){
        select.innerHTML=`<option value="" disabled>Choose a person</option>${personOptions(created.id)}`;
        select.value=String(created.id);
      }
      toast('Person added');
    }catch(error){err(error)}
  };
}
