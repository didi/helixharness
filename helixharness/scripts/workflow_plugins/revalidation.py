"""Require fresh tests and sealed core review after post-test plugin mutations."""
from __future__ import annotations

import hashlib
import subprocess
import time
from pathlib import Path

from .contract import PluginError, digest, require
from .storage import read_json, safe_path, write_json

MAX_ROUNDS = 3


def _file_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _evidence(repo, feature):
    return {
        'report': _file_digest(Path(repo) / 'docs/specs/active' / feature / 'verify-report.md'),
        'review': _file_digest(Path(repo) / '.helixharness/workflow' / feature / 'review-state.json'),
    }


def load(repo, feature):
    from .runtime import checked_receipt, feature_root
    path = feature_root(repo, feature) / 'revalidation.json'
    return checked_receipt(repo, read_json(path)) if path.exists() else None


def save(repo, feature, value):
    from .runtime import feature_root, seal
    value = dict(value)
    value.pop('controller_seal', None)
    value['controller_seal'] = seal(repo, value)
    write_json(feature_root(repo, feature) / 'revalidation.json', value)


def note_mutation(repo, feature, plan, binding, receipt):
    """Persist even failed/optional writer mutations; their code still needs validation."""
    from .runtime import code_material, protected_material
    steps = plan['bundle']['workflow']['steps']
    index = next(i for i, step in enumerate(steps) if step['id'] == binding['slot'])
    if any(s['id'] == 'archive' for s in steps[:index]):
        return  # Completion extensions cannot write code; violations stay blocked.
    late_manual = binding.get('trigger') == 'manual' and any(_evidence(repo, feature).values())
    if not late_manual and not any(s['id'] == 'apply.final_tests' for s in steps[:index]):
        return
    before = receipt.get('code_before')
    current = code_material(repo, feature, include_material=False)['fingerprint']
    if before is None or before == current:
        return
    previous = load(repo, feature) or {'round': 0, 'history': []}
    if previous.get('attempt_id') == receipt['attempt_id']:
        return
    history = previous.get('history', [])
    if previous.get('attempt_id'):
        history.append({k: v for k, v in previous.items() if k != 'history'})
    round_number = 1 + sum(item.get('binding_id') == binding['id'] and item.get('resolution') != 'no_review_impact'
                           for item in history)
    save(repo, feature, {'state': 'pending', 'round': round_number,
                        'attempt_id': receipt['attempt_id'], 'binding_id': binding['id'],
                        'code': current, 'previous_evidence': _evidence(repo, feature),
                        'can_assess_impact': receipt.get('protected_before') == protected_material(repo, feature),
                        'tests': [], 'history': history, 'created_at': time.time()})


def _review_impact(repo, feature, value):
    """Reuse only the original approvals, and only while the core gate verifies them."""
    from workflow import (
        ReviewScopeDrift, WorkflowError, archive_preflight, completed_archive_preflight,
        nested_frontmatter, read_regular,
    )

    if not value.get('can_assess_impact') or value['tests']:
        return None
    evidence = value['previous_evidence']
    current = _evidence(repo, feature)
    if not all(evidence.values()) or evidence['review'] != current['review']:
        return None
    try:
        completed = safe_path(repo, 'docs/specs/completed/' + feature)
        if completed.exists():
            # Archive moved the original report. Check its completed contract without
            # reusing a user's Archive-only acceptance as core approval.
            completed_archive_preflight(Path(repo), feature)
            report = nested_frontmatter(read_regular(completed / 'verify-report.md', 'verify-report.md'),
                                        'verify-report.md')
            if report.get('archive_review_decision') != 'user_accepted_changes':
                return {'ready': True, 'revalidation': 'no_review_impact'}
            return None
        gate = archive_preflight(Path(repo), feature, plugin_core='apply.finalize', allow_review_acceptance=False)
    except ReviewScopeDrift as exc:
        if evidence == current and not exc.finalizing and exc.choice['recommended_action'] == 'assess_relevance':
            return {'ready': False, 'action': 'assess_relevance', 'binding_id': value['binding_id'],
                    'changed_since_review': exc.choice['changed_since_review']}
    except WorkflowError:
        pass  # Missing or invalid approval cannot satisfy revalidation.
    else:
        if evidence == current or gate['archive_state'] == 'finalizing':
            return {'ready': True, 'revalidation': 'no_review_impact'}
    return None


def settle_unaffected(repo, feature):
    """Close an assessed round before the next plugin can change its snapshot."""
    value = load(repo, feature)
    if value and value['state'] == 'pending':
        impact = _review_impact(repo, feature, value)
        if impact and impact['ready']:
            value.update(state='completed', resolution='no_review_impact', completed_at=time.time())
            save(repo, feature, value)


def status(repo, feature, *, write_request=True):
    value = load(repo, feature)
    if value is None or value['state'] == 'completed':
        return {'ready': True, 'revalidation': 'not_required' if value is None else 'completed'}
    impact = _review_impact(repo, feature, value)
    if impact is not None:
        return impact
    from .runtime import feature_root
    request = {
        'feature': feature, 'round': value['round'], 'maximum_rounds': MAX_ROUNDS,
        'apply_workflow': str(feature_root(repo, feature) / 'workflow/apply.md'),
        'instructions': '保留已完成任务与首次 Apply baseline，从 Lite Apply 最终测试开始补验。'
                        '使用 verification-run 记录实际最终测试命令（JSON argv，不通过 shell 拼接）。'
                        '执行原有双轴独立评审并修复发现的问题；最后一次修改后重新测试和评审，更新 verify-report.md。'
                        '补验期间不执行插件，随后恢复原 before-core/after-core 边界；不能用直接归档确认、旧报告或手写收据替代补验。'
                        '有适配器的插件按请求收集真实文件或 response.txt，不修改原 Skill。',
    }
    path = feature_root(repo, feature) / 'revalidation-request.json'
    if write_request:
        write_json(path, request)
    return {'ready': False, 'action': 'revalidate_core' if value['round'] <= MAX_ROUNDS else 'revalidation_limit',
            'request_file': str(path), 'round': value['round'], 'maximum_rounds': MAX_ROUNDS,
            'reason': 'code_changed_after_tests', 'binding_id': value['binding_id']}


def run_verification(repo, feature, argv):
    """Run a host-selected real verification command and bind its exit/log to code."""
    from .runtime import code_material, feature_root, lock
    require(isinstance(argv, list) and argv and all(isinstance(v, str) and v and '\0' not in v for v in argv),
            'verification command must be a nonempty JSON argv array')
    with lock(repo, feature):
        value = load(repo, feature)
        require(value is not None and value['state'] == 'pending', 'no pending plugin revalidation')
        require(value['round'] <= MAX_ROUNDS, 'this plugin exceeded three mutation rounds; inspect conflicting plugins')
        before = code_material(repo, feature, include_material=False)['fingerprint']
        folder = safe_path(feature_root(repo, feature), 'revalidation-logs')
        folder.mkdir(exist_ok=True)
        path = folder / (str(time.time_ns()) + '.log')
        try:
            with path.open('w') as log:
                result = subprocess.run(argv, cwd=repo, stdout=log, stderr=subprocess.STDOUT, timeout=1800)
            exit_code = result.returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            exit_code = -1
            with path.open('a') as log:
                log.write('\n' + str(exc))
        after = code_material(repo, feature, include_material=False)['fingerprint']
        record = {'argv': argv, 'exit_code': exit_code, 'code_before': before, 'code_after': after,
                  'log': str(path), 'log_sha256': _file_digest(path), 'finished_at': time.time()}
        value['tests'].append(record)
        save(repo, feature, value)
        return {**record, 'ready': exit_code == 0 and before == after}


def try_complete(repo, feature):
    """Clear only against fresh core evidence; unchanged old APPROVE never suffices."""
    from .runtime import code_material
    value = load(repo, feature)
    if value is None or value['state'] == 'completed':
        return True
    impact = _review_impact(repo, feature, value)
    if impact is not None:
        return impact['ready']
    if value['round'] > MAX_ROUNDS:
        return False
    current = code_material(repo, feature, include_material=False)['fingerprint']
    # All latest commands per argv must pass for the final unchanged code snapshot.
    tests = {}
    for item in value['tests']:
        tests[digest(item['argv'])] = item
    if not tests or any(t['exit_code'] != 0 or t['code_before'] != current or t['code_after'] != current
                        or _file_digest(Path(t['log'])) != t['log_sha256'] for t in tests.values()):
        return False
    evidence = _evidence(repo, feature)
    if any(not evidence[k] or evidence[k] == value['previous_evidence'][k] for k in evidence):
        return False
    try:
        from workflow import archive_preflight
        archive_preflight(Path(repo), feature, plugin_core='apply.finalize', allow_review_acceptance=False)
    except (ValueError, PluginError):
        return False
    value.update(state='completed', code=current, evidence=evidence, completed_at=time.time())
    save(repo, feature, value)
    return True
