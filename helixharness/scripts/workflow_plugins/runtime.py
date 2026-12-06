"""Execution, immutable attempts, named artifact lineage and lifecycle gates."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import subprocess
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from .attempt_storage import attempt_directory, new_attempt_path, receipt_paths
from .contract import BEFORE_CORES, CORE, PluginError, canonical, digest, require, slot_boundary, validate
from .materials import artifact_content_digest, content_digest, is_manifest
from .resources import excluded, materialize, verify_materialized
from .result_protocol import (
    collect_receipt,
    result_schema,
    template,
    uses_receipt,
    validate_artifact_paths,
)
from .storage import (
    feature_state,
    filesystem_path,
    prepare_feature,
    private_root,
    read_json,
    safe_path,
    write_json,
)

READ_ONLY = ContextVar('plugin_read_only', default=False)


@contextmanager
def inspection():
    """Inspect existing evidence without freezing plans or creating gate requests."""
    token = READ_ONLY.set(True)
    try:
        yield
    finally:
        READ_ONLY.reset(token)


def feature_root(repo, feature):
    return safe_path(filesystem_path(private_root(repo, not READ_ONLY.get())), 'features/' + feature)


@contextmanager
def lock(repo, feature, *, post_archive=False):
    from workflow_plugins.file_lock import acquire
    require(post_archive or not safe_path(repo, 'docs/specs/completed/' + feature).exists(),
            'completed feature is read-only; start a new feature instead of executing plugins again')
    root = feature_root(repo, feature)
    root.mkdir(parents=True, exist_ok=True)
    path = safe_path(root, 'execution.lock')
    with path.open('a') as stream:
        try:
            acquire(stream, blocking=False)
        except BlockingIOError as exc:
            raise PluginError('another plugin execution owns this feature') from exc
        yield


def controller_key(repo, *, create=True):
    state = private_root(repo, create)
    path = safe_path(state, 'controller.key')
    if not create:
        key = path.read_bytes()
        require(len(key) == 32, 'invalid controller key')
        return key
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        key = path.read_bytes()
    else:
        key = os.urandom(32)
        with os.fdopen(fd, 'wb') as stream:
            stream.write(key)
    require(len(key) == 32, 'invalid controller key')
    return key


def seal(repo, value, *, create=True):
    return hmac.new(controller_key(repo, create=create), canonical(value).encode(), hashlib.sha256).hexdigest()


def git(repo, *arguments):
    result = subprocess.run(['git', '-C', str(repo), *arguments], capture_output=True)
    require(result.returncode == 0, 'cannot fingerprint repository code')
    return result.stdout


def code_material(repo, feature, *, include_material=True):
    """Tracked plus nonignored code; bookkeeping/artifacts never self-invalidate."""
    untracked = set(git(repo, 'ls-files', '--others', '--exclude-standard', '-z').split(b'\0'))
    names = set(git(repo, 'ls-files', '-z').split(b'\0')) | untracked
    entries = []
    for raw in sorted(names):
        if not raw:
            continue
        name = os.fsdecode(raw)
        if excluded(name) or name.startswith(('docs/specs/', 'docs/eval/')):
            continue
        path = safe_path(repo, name)
        if not path.exists():
            continue
        require(path.is_file(), 'nonregular code input')
        entries.append({'path': name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'mode': path.stat().st_mode & 0o777})
    if not include_material:
        return {'fingerprint': digest(entries)}
    # Read the same original Apply baseline as core Review. Before Apply, HEAD is
    # an honest current baseline, not a reconstructed completion receipt.
    apply_state = Path(repo) / '.helixharness/workflow' / feature / 'apply-state.json'
    state = read_json(apply_state) if apply_state.exists() else {}
    from workflow import _current_review_ref
    baseline = state.get('apply_baseline_head') or _current_review_ref(Path(repo))
    # Keep newly introduced files in new_files even after git add/commit.
    # Init files already present at bind-apply are excluded from that delta.
    baseline_names = set(git(repo, 'ls-tree', '-rz', '--name-only', str(baseline)).split(b'\0'))
    changed = git(repo, 'diff', '--name-only', '-z', '--no-renames', '--diff-filter=MDT', str(baseline))
    paths = [os.fsdecode(p) for p in changed.split(b'\0') if p]
    paths = [p for p in paths if not excluded(p) and not p.startswith(('docs/specs/', 'docs/eval/'))]
    patches = []
    for start in range(0, len(paths), 64):
        patches.append(git(repo, '--literal-pathspecs', 'diff', '--no-renames', '--no-ext-diff',
                           '--no-textconv', str(baseline), '--', *paths[start:start + 64]))
    diff = b''.join(patches).decode('utf-8', errors='replace')
    baseline_entries = {item['path']: item for item in state.get('apply_baseline_manifest', [])}
    new_files = []
    for entry in entries:
        name = entry['path']
        if os.fsencode(name) in baseline_names:
            continue
        if name in baseline_entries and baseline_entries[name].get('sha256') == entry['sha256']:
            continue
        data = safe_path(repo, name).read_bytes()
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            new_files.append({'path': name, 'binary': True, 'sha256': entry['sha256']})
        else:
            new_files.append({'path': name, 'content': text})
    material = canonical({'files': entries, 'diff': diff, 'new_files': new_files})
    require(len(material.encode()) <= 8 * 1024 * 1024, 'code input exceeds native material limit')
    return {'fingerprint': digest(entries), 'material': material}


def normalized_context(name, text):
    if name not in {'spec', 'tasks', 'verify_report'}:
        return text
    lines = text.splitlines(keepends=True)
    # Only the frontmatter's top-level lifecycle status is bookkeeping.
    if lines and lines[0].strip() == '---':
        in_stage_trace = False
        for index in range(1, len(lines)):
            if lines[index].strip() == '---':
                break
            if name == 'verify_report':
                # Archive changes this one field after its input gate passes.
                # Test evidence, review verdicts and other stage states stay bound.
                if lines[index] and not lines[index][0].isspace():
                    in_stage_trace = lines[index].strip() == 'stage_trace:'
                elif in_stage_trace and re.fullmatch(r'  archive: (pending|completed)\s*', lines[index]):
                    lines[index] = '  archive: <lifecycle>\n'
            elif lines[index].startswith('status:'):
                lines[index] = 'status: <lifecycle>\n'
    if name == 'tasks':
        status_column = None
        for index, line in enumerate(lines):
            dividers = list(re.finditer(r'(?<!\\)\|', line))
            cells = [line[left.end():right.start()].strip().strip('`').lower() for left, right in zip(dividers, dividers[1:])]
            if 'status' in cells:
                status_column = cells.index('status')
            elif not cells:
                status_column = None
            elif status_column is not None and status_column < len(cells) and re.search(r'\bT-[0-9]+\b', line):
                if cells[status_column] in {'pending', 'in_progress', 'completed', 'blocked'}:
                    start, end = dividers[status_column].end(), dividers[status_column + 1].start()
                    lines[index] = line[:start] + ' <task-state> ' + line[end:]
    return ''.join(lines)


def context_value(repo, feature, name, plugin):
    if name == 'feature':
        return feature
    require(plugin['permissions']['read_project'], 'context requires declared read_project permission')
    if name in {'spec', 'tasks', 'verify_report'}:
        active = safe_path(repo, 'docs/specs/active/' + feature)
        completed = safe_path(repo, 'docs/specs/completed/' + feature)
        require(not (active.exists() and completed.exists()), 'feature exists in both active and completed')
        # Archive moves the same contracts; their location is not an input change.
        filename = 'verify-report.md' if name == 'verify_report' else name + '.md'
        path = safe_path(active if active.exists() else completed, filename)
        require(path.is_file(), 'context artifact missing: ' + name)
        return normalized_context(name, path.read_text(encoding='utf-8'))
    if name == 'code':
        return code_material(repo, feature)['material']
    if name == 'manual_results':
        path = safe_path(feature_root(repo, feature), 'manual-results.json')
        return read_json(path) if path.exists() else []
    if name == 'environment':
        return read_json(safe_path(feature_root(repo, feature), 'environment.json'))
    raise PluginError('unknown context')


def bindings_before(plan, core_id):
    require(core_id in CORE, 'unknown protected core')
    steps = plan['bundle']['workflow']['steps']
    index = next(n for n, s in enumerate(steps) if s['id'] == core_id)
    slots = {s['id'] for s in steps[:index] if s['kind'] == 'slot'}
    return [b for b in plan['bundle']['bindings'] if b['slot'] in slots]


def boundary_slots(plan, core_id):
    require(core_id in CORE, 'unknown protected core')
    slots = []
    for step in plan['bundle']['workflow']['steps']:
        if step['id'] == core_id:
            return slots
        if step['kind'] == 'core':
            slots = []
        else:
            slots.append(step['id'])
    raise PluginError('missing protected core')


def lifecycle_slots(plan, side, core_id):
    return [s['id'] for s in plan['bundle']['workflow']['steps']
            if s['kind'] == 'slot' and slot_boundary(s) == (side, core_id)]


def stage_execution(plan):
    """Select stage dispatch from the full frozen plan, without executing plugins."""
    modes = dict.fromkeys(('propose', 'apply', 'archive'), 'native')
    if plan is None or not plan['bundle']['bindings']:
        return modes
    bindings = plan['bundle']['bindings']
    steps = {s['id']: s for s in plan['bundle']['workflow']['steps']}
    for stage, core in (('propose', 'propose'), ('apply', 'apply.implementation'), ('archive', 'archive')):
        own = any(slot_boundary(steps[b['slot']])[1].split('.')[0] == stage for b in bindings)
        preceding = bindings_before(plan, core)
        dependencies = any(gates_flow(b) or any(stage in targets for targets in b.get('core_context', {}).values())
                           for b in preceding)
        # Archive remains the final consumer of receipts and revalidation state.
        if own or dependencies or stage == 'archive':
            modes[stage] = 'enabled'
    return modes


def recorded_pass(repo, feature, binding):
    """Read completed execution status without revalidating its inputs or outputs."""
    receipt = latest(repo, feature, binding['id'])
    return checked_receipt(repo, receipt) if receipt and receipt['status'] == 'passed' else None


def stage_gate_receipt(repo, feature, plan, binding, core_id, *, consume_context=False):
    """Revalidate own-stage results and explicitly consumed core materials only."""
    step = next(s for s in plan['bundle']['workflow']['steps'] if s['id'] == binding['slot'])
    stage = core_id.split('.')[0]
    own_stage = slot_boundary(step)[1].split('.')[0] == stage
    consumes = consume_context and any(stage in targets for targets in binding.get('core_context', {}).values())
    if consumes or (own_stage and stage != 'archive'):
        return valid_receipt(repo, feature, plan, binding)
    return recorded_pass(repo, feature, binding)


def slot_has_valid_receipts(repo, feature, plan, bindings, *, recorded_only=False):
    try:
        return all((recorded_pass(repo, feature, binding) if recorded_only else
                    valid_receipt(repo, feature, plan, binding)) is not None for binding in bindings)
    except (PluginError, OSError, KeyError, ValueError):
        # Ordinary resume still reports the corrupt receipt in run_slot. Only
        # an explicit retry may create a new attempt without trusting that file.
        return False


def boundary_recovery(plan, binding, *, retry, error=None):
    step = next(s for s in plan['bundle']['workflow']['steps'] if s['id'] == binding['slot'])
    side, core = slot_boundary(step)
    return {'enabled': True, 'ready': False, 'action': 'resume_plugin_boundary',
            'binding_id': binding['id'], 'boundary': side + ':' + core,
            'resume_command': side + '-core', 'core': core, 'retry_required': retry,
            'retry_args': ['--retry', binding['id']] if retry else [],
            'error': error or '插件结果缺失或失效，请回到对应阶段边界；已执行的插件须显式 --retry。'}


def preceding_boundary_blocker(repo, feature, plan, side, core_id):
    """Report stale earlier prerequisites without executing them at this boundary."""
    steps = plan['bundle']['workflow']['steps']
    core_index = next(i for i, step in enumerate(steps) if step['id'] == core_id)
    current = set(lifecycle_slots(plan, side, core_id))
    preceding = {s['id'] for s in steps[:core_index] if s['kind'] == 'slot'} - current
    for binding in plan['bundle']['bindings']:
        if binding['slot'] not in preceding or not gates_flow(binding):
            continue
        error = None
        try:
            receipt = stage_gate_receipt(repo, feature, plan, binding, core_id,
                                         consume_context=side == 'before')
        except (PluginError, OSError, KeyError, ValueError) as exc:
            receipt, error = None, str(exc)
        if receipt is None:
            return boundary_recovery(plan, binding, retry=latest(repo, feature, binding['id']) is not None,
                                     error=error)
    return None


def plugin_for(plan, binding):
    return next(p for p in plan['bundle']['plugins'] if p['id'] == binding['plugin_id'])


def post_archive_slot(plan, slot):
    """Only explicitly frozen, read-only completion extensions may run after archive."""
    return any(s['id'] == slot and s.get('independent') and s.get('after') == 'archive'
               for s in plan['bundle']['workflow']['steps'])


def validate_recorded_artifacts(receipt, outputs):
    artifacts = outputs['artifacts']
    if 'artifacts_sha256' in receipt:
        require(artifact_content_digest(artifacts) == receipt['artifacts_sha256'], 'artifact content changed')
    else:
        validate_artifact_paths(artifacts)


def prerequisite_receipt(repo, feature, plan, consumer, producer, visiting=None):
    """An explicit artifact dependency validates the producer at every stage."""
    return valid_receipt(repo, feature, plan, producer, visiting)


def latest(repo, feature, binding_id):
    root = feature_root(repo, feature)
    attempts = receipt_paths(root, binding_id)
    if not attempts:
        return None
    receipt = read_json(safe_path(root, attempts[-1].relative_to(root).as_posix()))
    require(receipt.get('binding_id') == binding_id and attempt_directory(root, receipt) == attempts[-1].parent,
            'receipt directory identity mismatch')
    return receipt


def resolve_input_path(repo, value):
    """Resolve an explicit local path; keep relative paths confined to the project."""
    from .contract import input_location
    input_location(value)
    path = Path(value)
    return path.resolve() if path.is_absolute() else safe_path(repo, value)


def resolve_inputs(repo, feature, plan, binding, visiting=None, historical=None):
    plugin = plugin_for(plan, binding)
    inputs, lineage = {}, {}
    for name, ref in binding['inputs'].items():
        if 'literal' in ref:
            inputs[name] = ref['literal']
        elif 'file' in ref:
            path = resolve_input_path(repo, ref['file'])
            require(path.is_file() and path.stat().st_size <= 8 * 1024 * 1024, 'missing or oversized input file')
            inputs[name] = path.read_text(encoding='utf-8')
        elif 'file_path' in ref or 'directory' in ref:
            require(plugin['permissions']['read_project'], 'path input requires read_project')
            kind = 'file_path' if 'file_path' in ref else 'directory'
            path = resolve_input_path(repo, ref[kind])
            require(path.is_file() if kind == 'file_path' else path.is_dir(), 'input file/directory missing or wrong type')
            inputs[name] = str(path)
            lineage[name] = {'content_sha256': content_digest(path)}
        elif 'context' in ref:
            inputs[name] = context_value(repo, feature, ref['context'], plugin)
        else:
            source_id, output_name = ref['artifact'].rsplit('.', 1)
            producer = next(b for b in plan['bundle']['bindings'] if b['id'] == source_id)
            original = (historical or {}).get(name)
            if original:
                checked = checked_receipt(repo, latest(repo, feature, source_id))
                require(checked['attempt_id'] == original['attempt_id'] and checked['status'] == 'passed', 'upstream attempt changed during writer execution')
            else:
                checked = prerequisite_receipt(repo, feature, plan, binding, producer, visiting)
            require(checked is not None, 'upstream artifact invalid: ' + source_id)
            outputs_path = safe_path(feature_root(repo, feature), checked['outputs_path'])
            outputs = read_json(outputs_path)
            require(digest(outputs) == checked['outputs_sha256'], 'upstream outputs changed')
            require(output_name in outputs, 'named output missing: ' + output_name)
            inputs[name] = outputs[output_name]
            if original:
                require(digest(inputs[name]) == original['sha256'], 'upstream input changed during writer execution')
            lineage[name] = {'binding_id': source_id, 'attempt_id': checked['attempt_id'],
                             'output': output_name, 'sha256': digest(inputs[name])}
            if is_manifest(plugin_for(plan, producer), output_name):
                lineage[name]['content_sha256'] = artifact_content_digest(inputs[name])
    validate(inputs, plugin['inputs'], binding['id'] + '.inputs')
    from .plugin_configuration import parameters
    values = parameters(repo, feature, binding, plugin)
    validate(values, {**plugin['parameters'], 'required': []}, binding['id'] + '.parameters')
    if values != binding['parameters']:
        lineage['__plugin_parameters__'] = {'sha256': digest(values)}
    return inputs, lineage


def request_fingerprint(plan, binding, inputs, lineage):
    identity = dict(inputs)
    for name, ref in binding['inputs'].items():
        if ref == {'context': 'code'}:
            identity[name] = json.loads(inputs[name])['files']
    return fingerprint_digest(plan, binding, identity, lineage)


def fingerprint_digest(plan, binding, inputs, lineage):
    return digest({'bundle': plan['bundle']['digest'], 'binding': binding, 'inputs': inputs,
                   'lineage': lineage, 'source': plan['resource_digests'][binding['plugin_id']]})


def matches_request(repo, feature, plan, binding, receipt, inputs, lineage):
    return receipt['request_fingerprint'] == request_fingerprint(plan, binding, inputs, lineage)


def valid_receipt(repo, feature, plan, binding, visiting=None):
    visiting = set(visiting or ())
    require(binding['id'] not in visiting, 'artifact cycle')
    visiting.add(binding['id'])
    receipt = latest(repo, feature, binding['id'])
    if receipt is None:
        return None
    authentication = receipt.pop('controller_seal', None)
    require(authentication and hmac.compare_digest(authentication, seal(repo, receipt, create=False)), 'receipt controller seal invalid')
    if receipt['status'] != 'passed':
        return None
    # Writers also certify the resulting tree. A project-reading plugin without
    # declared inputs can discover files itself at its implementation boundary.
    permissions = plugin_for(plan, binding)['permissions']
    steps = plan['bundle']['workflow']['steps']
    position = next(i for i, s in enumerate(steps) if s['id'] == binding['slot'])
    implicit_code = not binding['inputs'] and permissions['read_project'] and (
        binding.get('trigger') == 'manual' or any(s['id'] == 'apply.implementation' for s in steps[:position]))
    if permissions['write_project'] or implicit_code:
        if receipt.get('code_after') != code_material(repo, feature, include_material=False)['fingerprint']:
            return None
    inputs, lineage = resolve_inputs(repo, feature, plan, binding, visiting)
    if not matches_request(repo, feature, plan, binding, receipt, inputs, lineage):
        return None
    outputs = read_json(safe_path(feature_root(repo, feature), receipt['outputs_path']))
    require(digest(outputs) == receipt['outputs_sha256'], 'output artifact digest mismatch')
    validate(outputs, plugin_for(plan, binding)['outputs'], 'stored outputs')
    if uses_receipt(plugin_for(plan, binding)):
        validate_recorded_artifacts(receipt, outputs)
    return receipt


def business_status(result):
    require(isinstance(result, dict) and set(result) == {'business_result', 'outputs'}, 'invalid execution envelope')
    require(result['business_result'] in {'pass', 'fail', 'unknown'}, 'unknown business result')
    outputs = result['outputs']
    require(isinstance(outputs, dict), 'outputs must be named object')
    # Only the reserved check envelope carries deterministic execution outcomes.
    # Generated test scenarios and arbitrary business data may themselves contain
    # words such as status=failed without representing a failed plugin run.
    checks = outputs.get('checks', [])
    require(isinstance(checks, list), 'reserved outputs.checks must be an array')
    required_checks = []
    for item in checks:
        require(isinstance(item, dict) and type(item.get('required', True)) is bool, 'invalid reserved check record')
        require(item.get('status') in {'passed', 'failed', 'pending', 'unknown'}, 'invalid reserved check status')
        if item.get('required', True):
            required_checks.append(item)
    if result['business_result'] == 'fail' or any(item['status'] == 'failed' for item in required_checks):
        return 'failed'
    if outputs.get('manual_pending') is True or any(item['status'] == 'pending' for item in required_checks):
        return 'pending'
    if result['business_result'] == 'unknown' or any(item['status'] == 'unknown' for item in required_checks):
        return 'unknown'
    return 'passed'


def begin_attempt(repo, feature, plan, binding, host):
    attempt_id = f'{time.time_ns():020d}-{uuid.uuid4().hex}'
    created_at = int(attempt_id.split('-', 1)[0]) / 1_000_000_000
    root = feature_root(repo, feature)
    history = receipt_paths(root, binding['id'])
    number = len(history) + 1
    relative_root = new_attempt_path(plan['bundle'], binding, attempt_id, number)
    output_root = safe_path(root, relative_root)
    output_root.mkdir(parents=True, mode=0o700)
    receipt = {'schema_version': 1, 'binding_id': binding['id'], 'attempt_id': attempt_id,
               'request_id': uuid.uuid4().hex, 'status': 'unknown', 'bundle_digest': plan['bundle']['digest'],
               'source_sha256': plan['resource_digests'][binding['plugin_id']], 'created_at': created_at,
               'attempt_path': relative_root, 'attempt_number': number}
    # Persist before preparing inputs; an interrupted retry invalidates old success.
    save_receipt(repo, output_root, receipt)
    return output_root, receipt


def save_receipt(repo, output_root, receipt):
    receipt.pop('controller_seal', None)
    receipt['controller_seal'] = seal(repo, receipt)
    write_json(output_root / 'receipt.json', receipt)


def checked_receipt(repo, receipt):
    value = dict(receipt)
    signature = value.pop('controller_seal', None)
    require(signature and hmac.compare_digest(signature, seal(repo, value, create=False)), 'receipt controller seal invalid')
    return value


def prepare_request(repo, feature, plan, binding, host, output_root, receipt):
    from .revalidation import settle_unaffected
    settle_unaffected(repo, feature)
    inputs, lineage = resolve_inputs(repo, feature, plan, binding)
    receipt.update({'request_fingerprint': request_fingerprint(plan, binding, inputs, lineage),
                    'input_sha256': digest(inputs), 'lineage': lineage,
                    'code_before': code_material(repo, feature, include_material=False)['fingerprint'],
                    'protected_before': protected_material(repo, feature)})
    receipt['prerequisite_receipts'] = {b['id']: digest(latest(repo, feature, b['id']))
                                        for b in plan['bundle']['bindings'][:plan['bundle']['bindings'].index(binding)] if gates_flow(b)}
    request = {'host': host, 'request_id': receipt['request_id'], 'binding': binding,
               'plugin': plugin_for(plan, binding), 'inputs': inputs, 'feature': feature}
    from .plugin_configuration import parameters
    request['binding'] = {**binding, 'parameters': parameters(repo, feature, binding, request['plugin'])}
    write_json(output_root / 'request.json', request)
    receipt['request_sha256'] = digest(request)
    return request


def protected_material(repo, feature):
    """Plugins cannot rewrite requirement contracts or core completion evidence."""
    paths = ['docs/specs/active/' + feature + '/' + name for name in ('spec.md', 'tasks.md', 'verify-report.md')]
    paths += ['.helixharness/workflow/' + feature + '/' + name for name in
              ('apply-state.json', 'review-state.json', 'archive-review-acceptance.json')]
    impact_path = '.helixharness/workflow/' + feature + '/review-impact.json'
    if safe_path(repo, impact_path).exists():
        paths.append(impact_path)
    completed = safe_path(repo, 'docs/specs/completed/' + feature)
    if completed.exists():
        paths += [p.relative_to(Path(repo).resolve()).as_posix() for p in sorted(completed.rglob('*')) if p.is_file() or p.is_symlink()]
    return digest({name: hashlib.sha256(safe_path(repo, name).read_bytes()).hexdigest()
                   if safe_path(repo, name).is_file() else None for name in paths})


def complete_attempt(repo, feature, plan, binding, output_root, receipt, result, execution):
    plugin = plugin_for(plan, binding)
    require(digest(read_json(output_root / 'request.json')) == receipt['request_sha256'], 'stored request changed')
    require(execution.get('request_id') == receipt['request_id'], 'execution request identity mismatch')
    require(isinstance(result, dict) and set(result) == {'business_result', 'outputs'}, 'invalid execution envelope')
    output_schema = plugin['outputs']
    validate(result['outputs'], output_schema, binding['id'] + '.outputs')
    state = business_status(result)
    require(receipt.get('protected_before', protected_material(repo, feature)) == protected_material(repo, feature),
            'plugin changed protected Spec/Tasks/core evidence; restore original contracts before continuing')
    require(plugin['permissions']['write_project'] or receipt['code_before'] == code_material(repo, feature, include_material=False)['fingerprint'], 'read-only plugin changed project code')
    inputs, lineage = resolve_inputs(repo, feature, plan, binding,
                                     historical=receipt.get('lineage') if plugin['permissions']['write_project'] else None)
    # A declared writer may change its bound code input, but never its spec,
    # parameters or upstream evidence. Its receipt is valid for the resulting code.
    original = read_json(output_root / 'request.json')['inputs']
    comparable = dict(inputs)
    if plugin['permissions']['write_project']:
        for name, ref in binding['inputs'].items():
            if ref == {'context': 'code'}:
                comparable[name] = original[name]
    require(matches_request(repo, feature, plan, binding, receipt, comparable, lineage), 'plugin inputs changed during execution')
    receipt['request_fingerprint'] = request_fingerprint(plan, binding, inputs, lineage)
    receipt['code_after'] = code_material(repo, feature, include_material=False)['fingerprint']
    if uses_receipt(plugin) and result['outputs']['artifacts']:
        receipt['artifacts_sha256'] = artifact_content_digest(result['outputs']['artifacts'])
    write_json(output_root / 'outputs.json', result['outputs'])
    receipt.update({'status': state, 'outputs_path': (output_root / 'outputs.json').relative_to(feature_root(repo, feature)).as_posix(),
                    'outputs_sha256': digest(result['outputs']), 'execution': execution})


def pause_for_configuration(repo, feature, binding, host, request, output_root, receipt):
    from .plugin_configuration import configuration_request
    handoff = configuration_request(repo, feature, binding, request['plugin'], host, request['inputs'])
    if not handoff:
        return False
    receipt.update({'status': 'pending', 'error': handoff['message'], 'configuration_request': handoff})
    save_receipt(repo, output_root, receipt)
    return True


def execute_binding(repo, feature, plan, binding, host, executor=None):
    """Run a caller-supplied executor under the same request and receipt contract."""
    output_root, receipt = begin_attempt(repo, feature, plan, binding, host)
    try:
        request = prepare_request(repo, feature, plan, binding, host, output_root, receipt)
        if pause_for_configuration(repo, feature, binding, host, request, output_root, receipt):
            return receipt
        response = executor(request, plan['resources'][binding['plugin_id']], output_root)
        complete_attempt(repo, feature, plan, binding, output_root, receipt, response['result'], response['execution'])
    except (PluginError, OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.TimeoutExpired) as exc:
        receipt.update({'status': 'blocked', 'error': str(exc)[:500]})
    from .revalidation import note_mutation
    note_mutation(repo, feature, plan, binding, receipt)
    save_receipt(repo, output_root, receipt)
    return receipt


def agent_handoff(repo, feature, receipt):
    root = attempt_directory(feature_root(repo, feature), receipt)
    packet = read_json(root / 'agent-request.json')
    require(digest(packet) == receipt['agent_request_sha256'], 'agent request changed')
    request = read_json(root / 'request.json')
    require(digest(request) == receipt['request_sha256'], 'stored request changed')
    require(read_json(root / 'inputs.json') == request['inputs'], 'input snapshot changed')
    require(read_json(root / 'output-schema.json') == request['plugin']['outputs'], 'output schema changed')
    plan = feature_state(repo, feature, freeze=False)
    verify_materialized(root / 'resources', plan['resources'][request['binding']['plugin_id']])
    if uses_receipt(request['plugin']):
        require(read_json(root / 'result-schema.json') == result_schema(request['plugin'], request['binding'], receipt['request_id']), 'result schema changed')
    return {'action': 'execute_skill', 'binding_id': receipt['binding_id'], 'attempt_id': receipt['attempt_id'],
            'request_id': receipt['request_id'], 'request_file': str(root / 'agent-request.json'),
            'result_file': packet['result_file']}


def prepare_agent_binding(repo, feature, plan, binding, host):
    output_root, receipt = begin_attempt(repo, feature, plan, binding, host)
    try:
        plugin = plugin_for(plan, binding)
        request = prepare_request(repo, feature, plan, binding, host, output_root, receipt)
        resource = plan['resources'][binding['plugin_id']]
        if pause_for_configuration(repo, feature, binding, host, request, output_root, receipt):
            return receipt
        resource_root = output_root / 'resources'
        materialize(resource_root, resource)
        write_json(output_root / 'inputs.json', request['inputs'])
        write_json(output_root / 'output-schema.json', plugin['outputs'])
        work = output_root / 'work'
        work.mkdir(mode=0o700)
        packet = {'request_id': request['request_id'], 'feature': feature,
                  'plugin': {key: plugin[key] for key in ('id', 'name', 'version', 'permissions')},
                  'binding': request['binding'], 'execution_mode': 'resource-agent',
                  'repo_root': str(Path(repo).resolve()), 'working_directory': str(work),
                  'resource_root': str(resource_root), 'entry_file': str(safe_path(resource_root, resource['entry'])),
                  'inputs_file': str(output_root / 'inputs.json'),
                  'output_schema_file': str(output_root / 'output-schema.json'),
                  'result_file': str(output_root / 'agent-result.json'),
                  'instructions': '当前 Agent 先读取 entry_file、inputs_file 与 output_schema_file，再按入口指令执行。'
                                  '关联资源按需读取，路径以 resource_root 为包根或引用文件所在目录解析；不得回读未冻结的原 Skill。'
                                  '可按 Skill/Agent 方法调用脚本、工具、MCP 或调度子 Agent；遵循当前宿主授权及插件能力声明。'
                                  'HelixHarness 不额外启动模型；内部子 Agent 仅在入口方法要求时使用，传递相同目录和约束，等待完成后汇总。'
                                  '脚本使用冻结路径和显式工作目录；依赖当前环境，不自动安装依赖或提升权限。'
                                  '资源目录与输入快照不可修改；临时文件和日志写 working_directory；业务改动仅在声明允许时写 repo_root。'
                                  '不得修改核心门禁、控制器状态或收据。缺少依赖、工具、授权或材料时返回 unknown 并说明，不能虚构通过。'
                                  '将 {business_result: pass|fail|unknown, outputs: {...}} 写入 result_file，再调用 submit-result。'}
        if 'skill_invocation' in request:
            packet['skill_invocation'] = request['skill_invocation']
            invocation = request['skill_invocation']
            packet['instructions'] = (f'调用模式：{invocation["mode"]}；阶段：{invocation["stage"]}。'
                                      '按原 Skill 对应模式和阶段执行，优先遵守该模式规则。' + packet['instructions'])
        from .materials import READING_INSTRUCTIONS, input_materials
        materials = input_materials(plan, binding, request['inputs'])
        if materials:
            packet['input_materials'] = materials
            packet['instructions'] += '按 input_materials 读取已配置的输入材料。' + READING_INSTRUCTIONS
        if uses_receipt(plugin):
            result_file = output_root / 'plugin-result.json'
            write_json(output_root / 'result-schema.json', result_schema(plugin, binding, request['request_id']))
            write_json(output_root / 'result-template.json', template(plugin, binding, request['request_id']))
            packet.update({'execution_mode': 'agent-receipt-v1', 'result_contract': plugin['adapter'],
                           'result_file': str(result_file), 'result_schema_file': str(output_root / 'result-schema.json'),
                           'result_template_file': str(output_root / 'result-template.json')})
            packet['instructions'] = packet['instructions'].replace(
                '将 {business_result: pass|fail|unknown, outputs: {...}} 写入 result_file，再调用 submit-result。',
                '先读取 result_schema_file 和 result_template_file；执行完 Skill 后将统一回执写入 result_file，再调用 submit-result。'
                '执行 Agent 负责适配回执，不要求改写 Skill。身份字段从模板原样回填，不自行生成。'
                '保留 Skill 原有的产物目录和文件名，不搬移产物，不统一写入 working_directory。'
                '绝对输出路径遵循 Skill；相对输出路径按 Skill 定义的基准解析，基准不明确时如实报告 unknown，不猜目录。'
                '若 Skill 完全未约定产物位置，可以使用 working_directory 保存本次产物。'
                'artifacts 逐项登记本次实际交付的 name、kind(file/directory) 和绝对 path。只登记真实产物，不用输入文件冒充。'
                '所有插件都必须根据真实执行证据填写 check(pass/fail/unknown)。操作成功可报告 pass；'
                '任意插件均可登记产物。result_contract.require_artifacts 为 true 时，报告 pass 必须交付至少一个实际文件或目录。'
                'execution_status 使用 completed/error/unknown，检查不通过仍可 completed。'
                '无论失败或无法判断，都尽量提交回执说明原因；先完成产物，再原子写入结果文件。')

        from .adapters import agent_dependency_check
        packet['dependency_check'] = agent_dependency_check(plugin, host)
        packet['instructions'] += ' ' + packet['dependency_check'].get('instructions', '')
        write_json(output_root / 'agent-request.json', packet)
        receipt.update({'status': 'awaiting_agent', 'agent_request_sha256': digest(packet)})
    except (PluginError, OSError, ValueError, KeyError, TypeError) as exc:
        receipt.update({'status': 'blocked', 'error': str(exc)[:500]})
    save_receipt(repo, output_root, receipt)
    return receipt


def submit_result(repo, feature, binding_id, attempt_id, request_id, file):
    """Accept a result only for the latest prepared request, never an arbitrary PASS."""
    initial = feature_state(repo, feature, freeze=False)
    target = next((b for b in initial['bundle']['bindings'] if b['id'] == binding_id), None) if initial else None
    archived = target is not None and post_archive_slot(initial, target['slot'])
    with lock(repo, feature, post_archive=archived):
        plan = feature_state(repo, feature, freeze=False)
        require(plan is not None, 'no plugin plan')
        binding = next((b for b in plan['bundle']['bindings'] if b['id'] == binding_id), None)
        require(binding is not None, 'unknown binding')
        receipt = latest(repo, feature, binding_id)
        require(receipt is not None, 'prepare the plugin before submitting a result')
        receipt = checked_receipt(repo, receipt)
        require(receipt['attempt_id'] == attempt_id and receipt['request_id'] == request_id, 'stale or mismatched agent request')
        require(receipt['status'] == 'awaiting_agent', 'attempt is not awaiting agent; retry explicitly')
        output_root = attempt_directory(feature_root(repo, feature), receipt)
        try:
            agent_handoff(repo, feature, receipt)
            # Preserve prerequisite completion; revalidate freshness within this stage.
            index = plan['bundle']['bindings'].index(binding)
            for earlier in plan['bundle']['bindings'][:index]:
                if gates_flow(earlier):
                    if plugin_for(plan, binding)['permissions']['write_project']:
                        previous = latest(repo, feature, earlier['id'])
                        require(previous is not None and checked_receipt(repo, previous)['status'] == 'passed' and
                                receipt.get('prerequisite_receipts', {}).get(earlier['id']) == digest(previous),
                                'preceding receipt changed during writer execution')
                    else:
                        core = slot_boundary(next(s for s in plan['bundle']['workflow']['steps']
                                                  if s['id'] == binding['slot']))[1]
                        require(stage_gate_receipt(repo, feature, plan, earlier, core) is not None,
                                'required preceding plugin invalid: ' + earlier['id'])
            plugin = plugin_for(plan, binding)
            execution = {'adapter': 'current-agent', 'request_id': request_id}
            if uses_receipt(plugin):
                fixed = output_root / 'plugin-result.json'
                require(filesystem_path(file) == filesystem_path(fixed), 'submit the HelixHarness-assigned result file')
                forbidden = (private_root(repo).resolve(), (Path(repo) / '.git').resolve(),
                             (Path(repo) / '.helixharness/workflow').resolve())
                result, status = collect_receipt(plugin, binding, request_id, fixed, forbidden_roots=forbidden,
                                                 allowed_roots=((output_root / 'work').resolve(),))
                execution.update({'adapter': 'agent-receipt-v1', 'status': status})
            else:
                result = read_json(Path(file))
            complete_attempt(repo, feature, plan, binding, output_root, receipt, result, execution)
        except (PluginError, OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.TimeoutExpired) as exc:
            receipt.update({'status': 'blocked', 'error': str(exc)[:500]})
        from .revalidation import note_mutation
        note_mutation(repo, feature, plan, binding, receipt)
        save_receipt(repo, output_root, receipt)
        result = {'action': 'result_recorded', 'ready': not automatic(binding) and receipt['status'] == 'passed', 'status': receipt['status'],
                'binding_id': binding_id, 'attempt_id': attempt_id, 'error': receipt.get('error'),
                # A slot can be entered directly, by its completion boundary, or
                # while a later boundary revisits stale prerequisites. Its position
                # alone cannot identify which controller entry must be resumed.
                'next_action': 'recheck_current_boundary' if automatic(binding) else 'manual_invocation_complete'}
        if not automatic(binding):
            from .guidance import attach_guidance
            return attach_guidance(result, repo, feature, read_json(output_root / 'request.json')['host'])
        return result


def collect_adapter_result(repo, feature, binding_id, attempt_id, request_id):
    plan = feature_state(repo, feature, freeze=False)
    binding = next((b for b in plan['bundle']['bindings'] if b['id'] == binding_id), None)
    require(binding is not None, 'unknown binding')
    receipt = checked_receipt(repo, latest(repo, feature, binding_id))
    require(receipt['attempt_id'] == attempt_id and receipt['request_id'] == request_id and
            receipt['status'] == 'awaiting_agent', 'stale adapter request')
    packet = agent_handoff(repo, feature, receipt)
    require(uses_receipt(plugin_for(plan, binding)), 'collect-result only accepts unified Agent receipts')
    return submit_result(repo, feature, binding_id, attempt_id, request_id, packet['result_file'])


def check(repo, feature, core_id='archive', *, freeze=True):
    if READ_ONLY.get() and not safe_path(private_root(repo), 'features/' + feature + '/plan.json').exists():
        return {'enabled': False, 'ready': True, 'bindings': []}
    plan = feature_state(repo, feature, freeze=freeze and not READ_ONLY.get())
    if plan is None:
        return {'enabled': False, 'ready': True, 'bindings': []}
    results, blockers = [], []
    for binding in bindings_before(plan, core_id):
        if not automatic(binding):
            try:
                receipt = latest(repo, feature, binding['id'])
                status, error = (checked_receipt(repo, receipt)['status']
                                 if receipt else 'not_triggered'), None
            except (PluginError, OSError, KeyError, ValueError, TypeError) as exc:
                status, error = 'invalid', str(exc)
            results.append({'binding_id': binding['id'], 'required': False, 'trigger': 'manual',
                            'status': status, 'error': error})
            continue
        try:
            consumes = any(core_id.split('.')[0] in targets for targets in binding.get('core_context', {}).values())
            receipt = stage_gate_receipt(repo, feature, plan, binding, core_id,
                                         consume_context=consumes and core_id in BEFORE_CORES)
            status = (receipt['status'] if receipt else 'not_triggered') if core_id == 'archive' else (
                'passed' if receipt else 'missing_or_stale')
            error = None
        except (PluginError, OSError, KeyError, ValueError) as exc:
            status, error = 'invalid', str(exc)
        results.append({'binding_id': binding['id'], 'required': binding['required'], 'status': status, 'error': error})
        if gates_flow(binding) and status != 'passed':
            blockers.append(binding['id'])
    if core_id == 'archive':
        from .revalidation import status
        validation = status(repo, feature, write_request=False)
        if not validation['ready']:
            return {**validation, 'enabled': True, 'blocked_bindings': blockers, 'bindings': results,
                    'revision': plan['bundle']['revision'], 'digest': plan['bundle']['digest']}
    return {'enabled': True, 'ready': not blockers, 'blocked_bindings': blockers, 'bindings': results,
            'revision': plan['bundle']['revision'], 'digest': plan['bundle']['digest']}


def enforce(repo, feature, core_id='archive'):
    result = check(repo, feature, core_id)
    require(result['ready'], 'required plugin gate blocked: ' + ', '.join(result.get('blocked_bindings', [])))
    return result


def automatic(binding: dict) -> bool:
    """Missing trigger retains the behavior of historical frozen plans."""
    return binding.get('trigger', 'auto') == 'auto'


def gates_flow(binding: dict) -> bool:
    return automatic(binding) and binding['required']


def run_plugin(repo, feature: str, binding_id: str, host: str, *, executor=None, retry=False) -> dict:
    """Explicitly invoke one frozen manual binding; never execute its dependencies."""
    plan = feature_state(repo, feature, freeze=False)
    require(plan is not None, '当前需求没有冻结工作流，请先创建需求。')
    binding = next((b for b in plan['bundle']['bindings'] if b['id'] == binding_id), None)
    require(binding is not None, '当前需求中不存在这个插件。')
    require(not automatic(binding), '此插件为自动触发，请通过原流程节点执行。')
    from .guidance import attach_guidance
    result = run_slot(repo, feature, binding['slot'], host, executor=executor, retry=retry, _manual_binding=binding_id)
    return attach_guidance(result, repo, feature, host)


def retry_target(repo, feature, plan, slots, requested):
    if not requested:
        return None
    candidates = [b for slot in slots for b in plan['bundle']['bindings']
                  if b['slot'] == slot and automatic(b)]
    if isinstance(requested, str):
        require(any(b['id'] == requested for b in candidates), 'retry binding is outside this boundary')
        require(receipt_paths(feature_root(repo, feature), requested), 'binding has no attempt to retry')
        return requested
    failed = [b for b in candidates if not slot_has_valid_receipts(repo, feature, plan, [b])
              and receipt_paths(feature_root(repo, feature), b['id'])]
    for binding in failed:
        if gates_flow(binding):
            return binding['id']
    require(len(failed) <= 1, 'multiple optional failures: specify --retry <binding_id>')
    return failed[0]['id'] if failed else None




def run_slot(repo, feature, slot, host, *, executor=None, retry=False, _manual_binding=None, _boundary_target=None):
    initial = feature_state(repo, feature)
    archived = initial is not None and post_archive_slot(initial, slot)
    with lock(repo, feature, post_archive=archived):
        plan = feature_state(repo, feature)
        if plan is None:
            return {'enabled': False, 'ready': True, 'attempts': []}
        steps = plan['bundle']['workflow']['steps']
        require(slot in {s['id'] for s in steps if s['kind'] == 'slot'}, 'unknown configured slot')
        archive_boundary = slot_boundary(next(s for s in steps if s['id'] == slot))[1] == 'archive'
        selected = [b for b in plan['bundle']['bindings'] if b['slot'] == slot
                    and (b['id'] == _manual_binding if _manual_binding else automatic(b))]
        if _manual_binding:
            require(len(selected) == 1 and not automatic(selected[0]), 'invalid manual invocation')
        if not selected:
            return {'enabled': True, 'ready': True, 'attempts': []}

        if _manual_binding:
            from .guidance import binding_preconditions
            readiness = binding_preconditions(repo, feature, plan, selected[0], host)
            require(not readiness['blockers'], '; '.join(item['message'] + ' ' + item.get('detail', '') for item in readiness['blockers']))
        else:
            if archived:
                from workflow import completed_archive_preflight
                completed_archive_preflight(Path(repo), feature)
            # Every archive slot depends on existing Apply evidence.
            slot_index = next(i for i, s in enumerate(steps) if s['id'] == slot)
            if not archived and any(s['id'] == 'apply.final_tests' for s in steps[:slot_index]):
                from .revalidation import status, try_complete
                validation = status(repo, feature, write_request=False) if archive_boundary else None
                if (not validation['ready'] if archive_boundary else not try_complete(repo, feature)):
                    return {'enabled': True, **(validation or status(repo, feature))}
            preceding_slots = {s['id'] for s in steps[:slot_index] if s['kind'] == 'slot'}
            for earlier in plan['bundle']['bindings']:
                if earlier['slot'] in preceding_slots and gates_flow(earlier):
                    core = slot_boundary(next(s for s in steps if s['id'] == slot))[1]
                    require(stage_gate_receipt(repo, feature, plan, earlier, core) is not None,
                            'required preceding slot incomplete: ' + earlier['id'])
            if not archived and any(s['id'] == 'apply.finalize' for s in steps[:slot_index]):
                from workflow import ReviewScopeDrift, archive_preflight
                try:
                    archive_preflight(Path(repo), feature, plugin_core='apply.finalize', allow_review_acceptance=False)
                except ReviewScopeDrift as exc:
                    if exc.finalizing:
                        raise
                    return {'enabled': True, **exc.choice, 'action': exc.choice['recommended_action']}
        target = _boundary_target
        if _manual_binding:
            target = _manual_binding if retry else None
        elif target is None:
            target = retry_target(repo, feature, plan, [slot], retry)
        retry_only = bool(retry or _boundary_target)
        attempts, ready = [], True
        for binding in selected:
            retry = binding['id'] == target
            if (not retry or _manual_binding is None) and slot_has_valid_receipts(
                    repo, feature, plan, [binding], recorded_only=archive_boundary):
                continue
            if retry_only and not retry:
                sibling = latest(repo, feature, binding['id'])
                if sibling:
                    sibling = checked_receipt(repo, sibling)
                if not gates_flow(binding) and sibling and sibling['status'] != 'awaiting_agent':
                    attempts.append({'binding_id': binding['id'], 'attempt_id': sibling['attempt_id'],
                                     'status': 'stale' if sibling['status'] == 'passed' else sibling['status']})
                    continue
                return boundary_recovery(plan, binding, retry=bool(sibling and sibling['status'] != 'awaiting_agent'))
            if retry and not _manual_binding and (executor is None):
                try:
                    outstanding = latest(repo, feature, binding['id'])
                    if outstanding and outstanding['status'] == 'awaiting_agent':
                        outstanding = checked_receipt(repo, outstanding)
                        inputs, lineage = resolve_inputs(repo, feature, plan, binding)
                        if matches_request(repo, feature, plan, binding, outstanding, inputs, lineage):
                            return {'enabled': True, 'ready': False, 'attempts': attempts,
                                    **agent_handoff(repo, feature, outstanding)}
                except (PluginError, OSError, KeyError, ValueError):
                    # Explicit recovery can replace an invalid old attempt.
                    pass
            previous = latest(repo, feature, binding['id']) if not retry else None
            if previous:
                previous = checked_receipt(repo, previous)
            if (previous and not retry and previous['status'] != 'awaiting_agent'
                    and not previous.get('configuration_request')):
                if gates_flow(binding) or _manual_binding:
                    return boundary_recovery(plan, binding, retry=True)
                attempts.append({'binding_id': binding['id'], 'attempt_id': previous['attempt_id'],
                                 'status': 'stale' if previous['status'] == 'passed' else previous['status'],
                                 'error': '可选插件结果失效或未通过，未重跑；输出不可供下游使用。'})
                continue
            ordinary = (executor is None)
            result = None
            if ordinary and not retry:
                previous = latest(repo, feature, binding['id'])
                if previous:
                    previous = checked_receipt(repo, previous)
                    inputs, lineage = resolve_inputs(repo, feature, plan, binding)
                    current = matches_request(repo, feature, plan, binding, previous, inputs, lineage)
                    if previous['status'] == 'awaiting_agent' and not current:
                        return boundary_recovery(plan, binding, retry=True)
                    if previous['status'] in {'awaiting_agent', 'failed', 'unknown', 'pending', 'blocked'} and current:
                        # Resume an outstanding request or retain a failed result until explicit retry.
                        result = previous
            if result is None:
                result = (prepare_agent_binding(repo, feature, plan, binding, host) if ordinary
                          else execute_binding(repo, feature, plan, binding, host, executor))
            if result['status'] == 'awaiting_agent':
                return {'enabled': True, 'ready': False, 'attempts': attempts,
                        **agent_handoff(repo, feature, result)}
            attempts.append({'binding_id': binding['id'], 'attempt_id': result['attempt_id'], 'status': result['status'], 'error': result.get('error')})
            if result.get('configuration_request'):
                return {'enabled': True, 'attempts': attempts, **result['configuration_request']}
            if (binding['required'] or _manual_binding) and result['status'] != 'passed':
                ready = False
                break
        return {'enabled': True, 'ready': ready, 'attempts': attempts}


def supplemental_context(repo, feature, plan, core_id):
    """Expose opted-in values and explicit reading instructions for typed artifacts."""
    from .materials import READING_INSTRUCTIONS, enabled, is_manifest
    stage = core_id.split('.')[0]
    materials = []
    for binding in bindings_before(plan, core_id):
        names = [name for name, targets in binding.get('core_context', {}).items() if stage in targets]
        if not names:
            continue
        try:
            receipt = valid_receipt(repo, feature, plan, binding)
            require(receipt is not None, 'supplemental context producer has no valid passed receipt')
            path = safe_path(feature_root(repo, feature), receipt['outputs_path'])
            outputs = read_json(path)
            require(digest(outputs) == receipt['outputs_sha256'], 'supplemental context outputs changed')
            for name in names:
                require(name in outputs, 'supplemental context output missing: ' + name)
                item = {'binding_id': binding['id'], 'plugin_id': binding['plugin_id'],
                        'output': name, 'stage': stage, 'attempt_id': receipt['attempt_id'],
                        'sha256': digest(outputs[name]), 'value': outputs[name]}
                if enabled(plan) and is_manifest(plugin_for(plan, binding), name):
                    validate_artifact_paths(outputs[name])
                    item.update(material_kind='artifact_manifest', reading_instructions=READING_INSTRUCTIONS)
                materials.append(item)
        except (PluginError, OSError, KeyError, ValueError):
            # Optional plugins keep their existing non-blocking policy. Invalid
            # material is never handed to the core, even if injection was selected.
            if gates_flow(binding):
                raise
    return materials


def before_core(repo, feature, core_id, host, *, executor=None, retry=False):
    require(core_id in BEFORE_CORES, 'plugins run only before Propose, Apply or Archive; Apply internal checks are removed')
    from .execution_projects import register_execution_project
    register_execution_project(repo)
    plan = prepare_feature(repo, feature) if core_id == "propose" else feature_state(repo, feature)
    if plan is None:
        return {'enabled': False, 'ready': True}
    results = []
    blocked = preceding_boundary_blocker(repo, feature, plan, 'before', core_id)
    if blocked:
        return blocked
    slots = lifecycle_slots(plan, 'before', core_id)
    target = retry_target(repo, feature, plan, slots, retry)
    for slot in slots:
        selected = [b for b in plan['bundle']['bindings'] if b['slot'] == slot and automatic(b)]
        if not selected:
            continue
        if slot_has_valid_receipts(repo, feature, plan, selected, recorded_only=core_id == 'archive'):
            continue
        result = run_slot(repo, feature, slot, host, executor=executor, retry=bool(retry), _boundary_target=target)
        results.append(result)
        if not result['ready']:
            return {**result, 'enabled': True, 'ready': False, 'slots': results}
    result = {**check(repo, feature, core_id), 'slots': results, 'plugin_sync': plan.get('startup_sync')}
    if result['ready']:
        try:
            result['supplemental_context'] = supplemental_context(repo, feature, plan, core_id)
        except (PluginError, OSError, KeyError, ValueError) as exc:
            return {**result, 'ready': False, 'error': str(exc)}
    return result


def after_core(repo, feature, core_id, host, *, executor=None, retry=False):
    from .guidance import attach_guidance
    from .execution_projects import register_execution_project
    register_execution_project(repo)
    result = _after_core(repo, feature, core_id, host, executor=executor, retry=retry)
    return attach_guidance(result, repo, feature, host, archive=core_id == 'archive')


def _after_core(repo, feature, core_id, host, *, executor=None, retry=False):
    """Run completion extensions immediately, without executing the next stage's prelude."""
    require(core_id in {'propose', 'apply.finalize', 'archive'}, 'unknown lifecycle end')
    if core_id == 'archive' and not safe_path(private_root(repo), 'features/' + feature + '/plan.json').exists():
        return {'enabled': False, 'ready': True}
    plan = feature_state(repo, feature)
    if plan is None:
        return {'enabled': False, 'ready': True}
    blocked = preceding_boundary_blocker(repo, feature, plan, 'after', core_id)
    if blocked:
        return blocked
    slots = lifecycle_slots(plan, 'after', core_id)
    results = []
    target = retry_target(repo, feature, plan, slots, retry)
    for slot in slots:
        selected = [b for b in plan['bundle']['bindings'] if b['slot'] == slot and automatic(b)]
        if not selected or slot_has_valid_receipts(repo, feature, plan, selected, recorded_only=core_id == 'archive'):
            continue
        result = run_slot(repo, feature, slot, host, executor=executor, retry=bool(retry), _boundary_target=target)
        results.append(result)
        if not result['ready']:
            return {**result, 'slots': results, 'boundary': 'after:' + core_id}
    if core_id == 'apply.finalize':
        from .revalidation import status, try_complete
        if not try_complete(repo, feature):
            return {**status(repo, feature), 'enabled': True, 'slots': results}
    return {'enabled': True, 'ready': True, 'slots': results, 'boundary': 'after:' + core_id}


def environment(repo, feature, path):
    """Provide explicit local environment input; it is never a completion receipt."""
    from workflow import feature_name
    feature_name(feature)
    supplied = read_json(Path(path))
    require(isinstance(supplied, dict), 'environment must be a JSON object')
    with lock(repo, feature):
        write_json(feature_root(repo, feature) / 'environment.json', supplied)
    return {'feature': feature, 'sha256': digest(supplied), 'note': 'Environment input saved locally; rerun the consuming slot.'}


def manual_results(repo, feature, path):
    """Import explicit human evidence, never a plugin PASS receipt."""
    try:
        from workflow import feature_name
    except ImportError:
        from scripts.workflow import feature_name
    feature_name(feature)
    supplied = read_json(Path(path))
    results = supplied.get('results') if isinstance(supplied, dict) else supplied
    require(isinstance(results, list), 'manual results must be an array or {results: [...]}')
    seen = set()
    for item in results:
        require(isinstance(item, dict), 'manual result must be an object')
        case_id = item.get('source_case_id')
        require(isinstance(case_id, str) and case_id.strip() and case_id not in seen, 'invalid or duplicate manual case identity')
        seen.add(case_id)
        require(item.get('status') in {'passed', 'failed', 'blocked', 'deferred', 'pending'}, 'invalid manual status')
        if item['status'] != 'pending':
            require(all(isinstance(item.get(k), str) and item[k].strip() for k in ('evidence', 'executed_by', 'executed_at')), 'non-pending manual result needs evidence, executed_by and executed_at')
    with lock(repo, feature):
        write_json(feature_root(repo, feature) / 'manual-results.json', results)
    return {'feature': feature, 'imported': len(results), 'sha256': digest(results), 'note': 'Human evidence imported; rerun the consuming slot.'}
