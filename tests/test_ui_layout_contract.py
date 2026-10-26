from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_JS = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
CORE_JS = (ROOT / "static" / "core.js").read_text(encoding="utf-8")
DIALOG_JS = (ROOT / "static" / "dialog.js").read_text(encoding="utf-8")
INTAKE_JS = (ROOT / "static" / "intake.js").read_text(encoding="utf-8")
AI_WORKSPACE_JS = (ROOT / "static" / "ai_workspace.js").read_text(encoding="utf-8")
CSS = (ROOT / "static" / "style.css").read_text(encoding="utf-8")
INDEX = (ROOT / "static" / "index.html").read_text(encoding="utf-8")


def test_patient_overview_uses_independent_column_flow():
    assert 'class="overview-columns"' in APP_JS
    assert 'class="overview-column overview-column-left"' in APP_JS
    assert 'class="overview-column overview-column-right"' in APP_JS
    assert 'overview-primary-grid' not in APP_JS
    assert 'overview-secondary-grid' not in APP_JS


def test_narrow_components_are_container_responsive():
    for token in (
        'container:problem-card / inline-size',
        'container:document-list / inline-size',
        'container:record-card / inline-size',
        '@container problem-card',
        '@container document-list',
        '@container record-card',
    ):
        assert token in CSS


def test_forms_use_available_space_instead_of_fixed_column_counts():
    assert '.form-grid{grid-template-columns:repeat(auto-fit' in CSS
    assert '.form-grid-3{grid-template-columns:repeat(auto-fit' in CSS


def test_inbox_does_not_put_documents_below_a_shared_height_pair():
    assert 'class="inbox-columns"' in APP_JS
    assert 'class="inbox-documents"' in APP_JS


def test_static_cache_token_advances_with_layout_contract():
    assert INDEX.count('2.3.2-workflow1') == 6


def test_dialog_component_owns_accessibility_behavior():
    assert 'role="dialog"' in DIALOG_JS
    assert 'aria-modal="true"' in DIALOG_JS
    assert "event.key==='Escape'" in DIALOG_JS
    assert "event.key!=='Tab'" in DIALOG_JS
    assert 'activeDialogRestoreTarget' in DIALOG_JS
    assert "removeModal:()=>closeModal()" in CORE_JS


def test_intake_copy_matches_automatic_persistence_and_local_dates():
    assert 'Automatically saved' in INTAKE_JS
    assert 'Needs review' in INTAKE_JS
    assert 'Reviewed by you' in INTAKE_JS
    assert 'Add a transcription' in INTAKE_JS
    assert 'openIntakePersonModal' in INTAKE_JS
    assert 'value="${localISODate()}"' in APP_JS
    assert 'new Date().toISOString().slice(0,10)' not in APP_JS


def test_ai_workspace_has_readiness_and_collapsible_mobile_controls():
    assert 'aiReadiness' in AI_WORKSPACE_JS
    assert 'Missing saved API key' in AI_WORKSPACE_JS
    assert 'toggleAIControls' in AI_WORKSPACE_JS
    assert 'ai-mobile-controls-bar' in APP_JS
    assert 'AI setup is required' in APP_JS
    assert '.ai-layout.controls-open .ai-sidebar-card' in CSS


def test_medication_course_flow_is_first_class_ui_not_generic_editing():
    assert 'openMedicationCourseModal' in APP_JS
    assert '/api/medications/bulk-lifecycle' in APP_JS
    assert 'Finish / update course' in APP_JS
    assert 'No separate reason is required for normal course completion.' in APP_JS
    assert '.med-course-group' in CSS
    assert 'await api(`/api/person/${pid}?_=${Date.now()}`)' in APP_JS
    assert 'class=\"med-course-row' in APP_JS
    assert 'class=\"med-course-input\" type=\"checkbox\"' in APP_JS
    assert 'ensureMedicationCoursePickerStyles()' in APP_JS
    assert 'medCourseRuntimeStylesV3' in APP_JS
    assert '.med-course-input{appearance:auto' in CSS
    assert '.med-course-list{display:block;height:auto' in CSS
    assert 'overflow:visible!important' in APP_JS
    assert 'med-course-choice' not in APP_JS


def test_medication_tab_keeps_current_rows_visible_and_collapses_history():
    assert "const CURRENT_MEDICATION_STATUSES=new Set(['active','needs_confirmation','on_hold'])" in APP_JS
    assert 'd.medications.filter(isCurrentMedication)' in APP_JS
    assert 'medicationHistoryHTML(historicalMedications)' in APP_JS
    assert '<details class="medication-history-drawer">' in APP_JS
    assert 'completed, discontinued, or historical' in APP_JS
