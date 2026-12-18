"""Protocol contract tests; a separate recorded native-app check proves the real plugin."""
import asyncio
import base64
import io
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from eve_bridge.computer import codex_auth, codex_computer
from eve_bridge.computer.codex_computer import CodexComputerAgent, failure_reason, supported_model
from eve_bridge.daemon import Daemon


class Process:
    def __init__(self, *, available=True, mode='complete', answer_schema=None, config_model=None, catalog=None):
        self.config_model, self.catalog = config_model, catalog
        self.stdout = asyncio.StreamReader(limit=32*1024*1024)
        self.stdin = self
        self.returncode = None
        self.requests = []
        self.available, self.mode = available, mode
        self.answer_schema = answer_schema or {'type': 'object', 'properties': {}}
        self.started = asyncio.Event()
        self.finished = asyncio.Event()

    def out(self, obj):
        import json
        self.stdout.feed_data((json.dumps(obj)+'\n').encode())

    def event(self, method, **params):
        self.out({'method': method, 'params': {'threadId': 'thread', **params}})

    def write(self, data):
        import json
        m = json.loads(data)
        self.requests.append(m)
        method = m.get('method')
        result = {}
        if method == 'initialize':
            result = {'userAgent': 'test'}
        elif method == 'thread/start':
            result = {'thread': {'id': 'thread'}, 'model': m['params'].get('model') or self.config_model}
        elif method == 'config/read' and self.config_model is not None:
            result = {'config': {'model': self.config_model}, 'origins': {}}
        elif method == 'model/list' and self.catalog is not None:
            result = {'data': self.catalog, 'nextCursor': None}
        elif method == 'mcpServerStatus/list':
            if not m['params'].get('cursor'):
                result = {'data': [{'name': 'other', 'tools': {'js': {}}}], 'nextCursor': 'page2'}
            else:
                result = {'data': [{'name': 'cua_repl', 'tools': {'js': {}}}] if self.available else [], 'nextCursor': None}
        elif method == 'turn/start':
            result = {'turn': {'id': 'turn'}}
            self.started.set()
            self.event('item/completed', item={'type': 'agentMessage', 'phase': 'commentary', 'text': 'Opening Calculator'})
            if self.mode == 'approval':
                self.out({'id': 100, 'method': 'mcpServer/elicitation/request', 'params': {
                    'threadId': 'thread', 'serverName': 'cua_repl', 'mode': 'form',
                    'message': 'Allow Computer Use to use "Calculator"?', 'requestedSchema': self.answer_schema}})
            elif self.mode == 'disconnect':
                self.stdout.feed_eof()
            elif self.mode == 'complete':
                self.complete()
            elif self.mode == 'refused':
                self.event('turn/completed', turn={'id': 'turn', 'status': 'failed', 'error': REFUSED_TURN})
        elif method == 'turn/interrupt':
            self.event('turn/completed', turn={'id': 'turn', 'status': 'interrupted'})
        elif method == 'turn/steer':
            result = {'turnId': 'turn'}
        elif m.get('id') == 100:
            self.complete()
        if method and 'id' in m and self.mode != 'disconnect':
            self.out({'id': m['id'], 'result': result})

    def complete(self):
        self.event('item/completed', item={'id': 'cua-call', 'type': 'mcpToolCall', 'server': 'cua_repl',
            'tool': 'js', 'status': 'completed', 'result': {'content': [{'type': 'text', 'text': 'Window: Calculator. Value: 4'}]}})
        self.event('item/completed', item={'type': 'agentMessage', 'phase': 'final_answer', 'text': 'Calculator displays 4.'})
        self.event('turn/completed', turn={'id': 'turn', 'status': 'completed'})

    async def drain(self):
        pass

    def terminate(self):
        self.returncode = 0
        if not self.stdout.at_eof():
            self.stdout.feed_eof()
        self.finished.set()

    kill = terminate

    async def wait(self):
        await self.finished.wait()
        return self.returncode


# The words of the live refusal of 2026-12-17, with a made-up model name: a turn's error carries the service's
# JSON reply as a string.
REFUSED_TURN = {'message': '{"type":"error","status":400,"error":{"type":"invalid_request_error","message":'
                           '"The \'gpt-9-nova\' model is not supported when using Codex with a ChatGPT account.",'
                           '"code":"model_not_found"}}', 'codexErrorInfo': 'other'}
CATALOG = [{'id': 'gpt-8-terra', 'isDefault': True, 'hidden': False}, {'id': 'gpt-8-nova', 'isDefault': False},
           {'id': 'gpt-7-nova', 'isDefault': False}, {'id': 'gpt-9-nova-lab', 'hidden': True}]


def run_task(environ=None, **process):
    """One task against a fake app-server built with ``process``: (the result, the events, the fake)."""
    events = []
    async def go():
        p = Process(**process)                    # inside the loop: its stream belongs to it
        async def spawn(*a, **kw): return p
        async def ask(q): raise AssertionError(q)
        with patch('asyncio.create_subprocess_exec', spawn), patch.dict('os.environ', environ or {}):
            return await CodexComputerAgent(on_event=events.append, ask_user=ask).run('Compute 2+2'), p
    final, p = asyncio.run(go())
    return final, events, p


def thread_start(p):
    return next(m['params'] for m in p.requests if m.get('method') == 'thread/start')


def test_supported_model_keeps_an_offered_model_and_replaces_one_the_account_lacks():
    assert supported_model('gpt-8-nova', CATALOG) == ''                 # offered: Codex's own choice stands
    assert supported_model('gpt-9-nova', CATALOG) == 'gpt-8-nova'       # same family, the catalog's first
    assert supported_model('gpt-9-vega', CATALOG) == 'gpt-8-terra'      # no such family: the account's default
    assert supported_model('gpt-9-lab', CATALOG) == 'gpt-8-terra'       # a hidden model is never the stand-in
    assert supported_model('gpt-9-vega', [{'id': 'a-one'}, {'id': 'b-two'}]) == 'a-one'   # no default marked
    assert supported_model('', CATALOG) == '' and supported_model('gpt-9-nova', []) == ''  # nothing to judge by
    assert supported_model('gpt-9-nova', [None, {'id': 7}, 'x']) == ''  # a malformed catalog judges nothing


def test_failure_reason_reads_the_services_words_and_bounds_them():
    assert failure_reason(REFUSED_TURN) == ("The 'gpt-9-nova' model is not supported when using Codex with a "
                                            "ChatGPT account. (model_not_found)")
    assert failure_reason({'message': 'plain  words\nhere'}) == 'plain words here'
    assert failure_reason({'message': '[1, 2]'}) == '[1, 2]'            # JSON, but not the service's error shape
    assert failure_reason(None) == failure_reason({}) == failure_reason({'message': 7}) == ''
    assert len(failure_reason({'message': 'x' * 900})) == 300


def test_a_configured_model_the_account_lacks_is_replaced_before_the_thread_starts(caplog):
    with caplog.at_level('WARNING', logger='eve_bridge.computer.codex_computer'):
        final, _, p = run_task(config_model='gpt-9-nova', catalog=CATALOG)
    assert final == 'Calculator displays 4.'
    assert thread_start(p)['model'] == 'gpt-8-nova'
    methods = [m.get('method') for m in p.requests]
    assert methods.index('model/list') < methods.index('thread/start')   # one thread, started right
    assert methods.count('thread/start') == 1
    line = next(r.getMessage() for r in caplog.records if 'does not offer' in r.getMessage())
    assert "'gpt-9-nova'" in line and "'gpt-8-nova'" in line and 'config.toml' in line


def test_an_offered_model_and_an_unreadable_catalog_leave_the_thread_alone(caplog):
    with caplog.at_level('WARNING', logger='eve_bridge.computer.codex_computer'):
        for process in (dict(config_model='gpt-8-nova', catalog=CATALOG),   # offered
                        dict(config_model='gpt-9-nova'),                    # no catalog answer
                        dict(catalog=CATALOG)):                             # no configured model
            final, _, p = run_task(**process)
            assert final == 'Calculator displays 4.' and 'model' not in thread_start(p)
    assert not [r for r in caplog.records if 'does not offer' in r.getMessage()]


def test_eve_codex_model_is_the_owners_choice_and_is_checked_the_same_way(caplog):
    _, _, p = run_task({'EVE_CODEX_MODEL': 'gpt-7-nova'}, config_model='gpt-9-nova', catalog=CATALOG)
    assert thread_start(p)['model'] == 'gpt-7-nova'
    assert 'config/read' not in [m.get('method') for m in p.requests]     # the setting decides; the config is not asked
    with caplog.at_level('WARNING', logger='eve_bridge.computer.codex_computer'):
        _, _, p = run_task({'EVE_CODEX_MODEL': 'gpt-9-vega'}, config_model='gpt-8-nova', catalog=CATALOG)
    assert thread_start(p)['model'] == 'gpt-8-terra'
    assert any('EVE_CODEX_MODEL' in r.getMessage() and "'gpt-9-vega'" in r.getMessage() for r in caplog.records)
    _, _, p = run_task({'EVE_CODEX_MODEL': 'gpt-7-nova'}, config_model='gpt-8-nova')   # no catalog: still sent
    assert thread_start(p)['model'] == 'gpt-7-nova'


def test_a_refused_turn_tells_the_owner_and_the_log_why(caplog):
    with caplog.at_level('WARNING', logger='eve_bridge.computer.codex_computer'):
        final, events, _ = run_task(mode='refused', config_model='gpt-9-nova')   # no catalog: nothing replaced it
    assert final == ("Codex could not complete the task: The 'gpt-9-nova' model is not supported when using Codex "
                     "with a ChatGPT account. (model_not_found). The requested result is not verified.")
    assert events[-1].kind == 'error' and events[-1].text == final
    logged = [r.getMessage() for r in caplog.records]
    assert any('turn ended failed on model gpt-9-nova' in m and 'model_not_found' in m for m in logged)


def test_a_failed_turn_with_no_reason_keeps_the_plain_message():
    with patch.object(codex_computer, 'failure_reason', lambda error: ''):
        final, _, _ = run_task(mode='refused')
    assert final == 'Codex could not complete the task. The requested result is not verified.'


def test_a_refused_request_and_a_silent_one_are_logged_by_name_with_stderr(caplog):
    async def go():
        p = Process()
        p.stderr = asyncio.StreamReader()
        p.stderr.feed_data(b'\x1b[31mERROR\x1b[0m the plugin is missing\n')
        async def spawn(*a, **kw):
            assert kw['stderr'] == asyncio.subprocess.PIPE
            return p
        async def ask(q): raise AssertionError(q)
        agent = CodexComputerAgent(on_event=lambda e: None, ask_user=ask, rpc_timeout=.2)
        with patch('asyncio.create_subprocess_exec', spawn):
            await agent._launch()
            await asyncio.sleep(0)
            future = asyncio.ensure_future(agent._rpc('thread/resume', {}))
            await asyncio.sleep(0)
            p.requests.clear()
            # the fake answered with a result; answer a second request with an error, and a third not at all
            agent._seq += 100
            refused = asyncio.ensure_future(agent._rpc('thread/fork', {}))
            await asyncio.sleep(0)
            await future
            p.mode = 'disconnect'                                         # the fake now answers nothing
            silent = asyncio.ensure_future(agent._rpc('thread/list', {}))
            results = await asyncio.gather(refused, silent, return_exceptions=True)
            await agent._close()
            return results
    Process_write = Process.write
    def write(self, data):
        import json
        m = json.loads(data)
        if m.get('method') == 'thread/fork':
            self.requests.append(m)
            self.out({'id': m['id'], 'error': {'code': -32600, 'message': 'no such thread'}})
        else:
            Process_write(self, data)
    with patch.object(Process, 'write', write), caplog.at_level('WARNING', logger='eve_bridge.computer.codex_computer'):
        refused, silent = asyncio.run(go())
    assert str(refused) == 'Codex rejected a protocol request.' and isinstance(silent, TimeoutError)
    logged = [r.getMessage() for r in caplog.records]
    assert any(m.startswith('codex: thread/fork failed: no such thread') and 'stderr: ERROR the plugin is missing' in m
               for m in logged)
    assert any(m.startswith('codex: thread/list got no reply in 0 s') for m in logged)


def start_with(silent_on, *, working=1, **agent):
    """Run one task where the first app-servers answer nothing to the request ``silent_on``, and ``working`` more
    answer everything: (the result, the fakes spawned, the events)."""
    events = []
    async def go():
        made = []
        async def spawn(*a, **kw):
            p = Process()
            if len(made) < silent_on[1]:
                p.silent = silent_on[0]
            made.append(p)
            return p
        async def ask(q): raise AssertionError(q)
        with patch('asyncio.create_subprocess_exec', spawn):
            final = await CodexComputerAgent(on_event=events.append, ask_user=ask, **agent).run('Compute 2+2')
        return final, made
    Process_write = Process.write
    def write(self, data):
        import json
        m = json.loads(data)
        if m.get('method') == getattr(self, 'silent', None):
            self.requests.append(m)                # heard, never answered
        else:
            Process_write(self, data)
    with patch.object(Process, 'write', write):
        final, made = asyncio.run(go())
    return final, made, events


def test_an_app_server_that_answers_nothing_at_the_start_is_replaced_once(caplog):
    for silent in ('initialize', 'thread/start', 'mcpServerStatus/list'):
        caplog.clear()
        with caplog.at_level('WARNING', logger='eve_bridge.computer.codex_computer'):
            final, made, _ = start_with((silent, 1), start_timeout=.05)
        assert final == 'Calculator displays 4.', silent
        assert len(made) == 2 and made[0].returncode == 0             # the silent one was closed
        sent = [m.get('method') for p in made for m in p.requests]
        assert sent.count('turn/start') == 1                          # the goal went out once, to the new one
        assert not any(m.get('method') == 'turn/start' for m in made[0].requests)
        logged = [r.getMessage() for r in caplog.records]
        assert any(m.startswith(f'codex: {silent} got no reply') for m in logged)
        assert any('starting a new one, once' in m for m in logged)


def test_two_silent_starts_fail_the_task_and_a_silent_turn_is_never_sent_again():
    final, made, events = start_with(('initialize', 2), start_timeout=.05)
    assert final == 'Codex could not start or timed out. No alternate UI automation was used.'
    assert len(made) == 2 and events[-1].kind == 'error'               # once more, not for ever
    # the goal itself unanswered: that is work in doubt, so there is no second app-server and no second send
    final, made, _ = start_with(('turn/start', 1), start_timeout=.05, rpc_timeout=.05)
    assert final == 'Codex could not start or timed out. No alternate UI automation was used.'
    assert len(made) == 1 and [m.get('method') for m in made[0].requests].count('turn/start') == 1


def test_inventory_pagination_progress_result_and_no_credentials():
    async def go():
        p = Process()
        events = []
        async def spawn(*args, **kw):
            assert args[1:] == ('app-server', '--listen', 'stdio://')
            assert 'CODEX_APP_TOOLS_PIPE_PATH' not in kw['env']
            return p
        async def ask(q):
            raise AssertionError(q)
        agent = CodexComputerAgent(on_event=events.append, ask_user=ask)
        with patch('asyncio.create_subprocess_exec', spawn):
            assert await agent.run('Compute 2+2') == 'Calculator displays 4.'
        assert not agent.running and agent.ui_evidence[0]['state'].endswith('4')
        assert any(e.kind == 'progress' and e.text == 'Opening Calculator' for e in events)
        assert any(e.kind == 'final' for e in events)
        start = next(m['params'] for m in p.requests if m.get('method') == 'thread/start')
        assert start['ephemeral'] and start['approvalPolicy'] == 'on-request' and start['sandbox'] == 'read-only'
        assert 'model' not in start
    asyncio.run(go())
    with patch.dict('os.environ', {'CODEX_APP_TOOLS_PIPE_PATH': 'secret', 'OPENAI_API_KEY': 'secret', 'HOME': '/tmp/home'}):
        assert 'OPENAI_API_KEY' not in codex_auth.launch_environment()[0]
        assert codex_auth.launch_environment()[0]['HOME'] == '/tmp/home'


def test_missing_tool_never_starts_a_turn_positive_control_in_previous_test():
    async def go():
        p = Process(available=False)
        async def spawn(*a, **kw): return p
        async def ask(q): raise AssertionError(q)
        agent = CodexComputerAgent(on_event=lambda e: None, ask_user=ask)
        with patch('asyncio.create_subprocess_exec', spawn):
            assert 'no cua_repl.js' in await agent.run('do something')
        assert not any(m.get('method') == 'turn/start' for m in p.requests)
    asyncio.run(go())


def test_approvals_are_once_explicit_and_unknown_forms_fail_closed():
    async def go(answer, schema=None):
        p = Process(mode='approval', answer_schema=schema)
        questions = []
        async def spawn(*a, **kw): return p
        async def ask(q):
            questions.append(q)
            return answer
        agent = CodexComputerAgent(on_event=lambda e: None, ask_user=ask)
        with patch('asyncio.create_subprocess_exec', spawn):
            await agent.run('Compute 2+2')
        reply = next(m for m in p.requests if m.get('id') == 100)
        assert '_meta' not in reply.get('result', {})  # no saved/always permission
        return reply, questions
    for answer, expected in [('yes', 'accept'), ('no', 'decline'), ('yes but not yet', 'decline'), ('', 'decline')]:
        reply, questions = asyncio.run(go(answer))
        assert reply['result']['action'] == expected
        assert questions and 'Calculator' in questions[0]
    reply, questions = asyncio.run(go('yes', {'type': 'object', 'properties': {'secret': {'type': 'string'}}}))
    assert reply['result']['action'] == 'decline' and not questions


def test_cancel_while_approval_waits_interrupts_turn_and_cleans_up():
    async def go():
        p = Process(mode='approval')
        asking = asyncio.Event()
        async def spawn(*a, **kw): return p
        async def ask(q):
            asking.set()
            await asyncio.Future()
        agent = CodexComputerAgent(on_event=lambda e: None, ask_user=ask)
        with patch('asyncio.create_subprocess_exec', spawn):
            run = asyncio.create_task(agent.run('Compute 2+2'))
            await asking.wait()
            agent.cancel()
            assert 'stopped' in await asyncio.wait_for(run, 1)
        assert any(m.get('method') == 'turn/interrupt' for m in p.requests)
        assert not any(m.get('id') == 100 for m in p.requests)
        assert p.returncode == 0 and not agent.running
    asyncio.run(go())


def test_steering_and_disconnect():
    async def go():
        p = Process(mode='hold')
        async def spawn(*a, **kw): return p
        async def ask(q): return 'no'
        agent = CodexComputerAgent(on_event=lambda e: None, ask_user=ask, rpc_timeout=.2)
        with patch('asyncio.create_subprocess_exec', spawn):
            run = asyncio.create_task(agent.run('test'))
            await p.started.wait()
            for _ in range(10):
                if agent.turn_id:
                    break
                await asyncio.sleep(0)
            assert agent.steer('Use 3+3 instead')
            await asyncio.sleep(.01)
            assert any(m.get('method') == 'turn/steer' for m in p.requests)
            p.stdout.feed_eof()
            assert 'disconnected' in await asyncio.wait_for(run, 1)
    asyncio.run(go())


def test_daemon_factory_routes_shared_task_contract_to_codex():
    host = SimpleNamespace()
    agent = Daemon._make_agent(host, lambda e: None, lambda q: None)
    # Codex behind the launch reflex (app_reflex.py): built on handoff, with Codex's contract.
    assert agent.provider == 'codex' and agent._inner is None
    assert isinstance(agent._make_inner(), CodexComputerAgent)
    assert host._active_agent is agent


def browser_result(tab_id='7', state_id='7', data=None):
    out = io.BytesIO()
    Image.new('RGB', (16, 12), 'blue').save(out, format='PNG')
    return {'content': [
        {'type': 'text', 'text': f'EVE_BROWSER_CAPTURE {{"tabId":"{tab_id}"}}'},
        {'type': 'text', 'text': f'Browser tab: {state_id}, Title: "Example", URL: "https://example.com/".\n0 AXWebArea Example'},
        {'type': 'image', 'mimeType': 'image/png', 'data': data or base64.b64encode(out.getvalue()).decode()},
    ]}


def notify_browser(agent, result, thread='thread'):
    agent._notification({'method': 'item/completed', 'params': {'threadId': thread, 'item': {
        'id': 'capture', 'type': 'mcpToolCall', 'server': 'cua_repl', 'tool': 'js',
        'status': 'completed', 'result': result}}})


def test_browser_image_is_bound_to_the_observed_task_tab_and_verified_bytes():
    agent = CodexComputerAgent(on_event=lambda e: None, ask_user=lambda q: None)
    agent.thread_id = 'thread'
    notify_browser(agent, browser_result(), thread='other')
    assert not agent.browser_used and agent.browser_screenshot is None
    notify_browser(agent, browser_result())
    assert agent.browser_used and agent.browser_tab_id == '7'
    assert agent.browser_screenshot.mime == 'image/png'
    assert agent.ui_evidence and 'Browser tab: 7,' in agent.ui_evidence[-1]['state']
    with Image.open(io.BytesIO(agent.browser_screenshot.data)) as im:
        assert im.size == (16, 12) and im.getpixel((0, 0)) == (0, 0, 255)
    for bad in (browser_result(state_id='8'), browser_result(data='invalid!'),
                browser_result(data=base64.b64encode(b'not an image').decode()),
                {**browser_result(), 'isError': True},
                {'content': browser_result()['content'][1:]},
                {'content': browser_result()['content'][:1] + browser_result()['content'][2:]}):
        notify_browser(agent, browser_result())  # a known good image must be invalidated
        assert agent.browser_screenshot is not None
        notify_browser(agent, bad)
        assert agent.browser_screenshot is None


def test_new_cua_action_invalidates_previous_browser_picture():
    agent = CodexComputerAgent(on_event=lambda e: None, ask_user=lambda q: None)
    agent.thread_id = 'thread'
    notify_browser(agent, browser_result())
    agent._notification({'method': 'item/started', 'params': {'threadId': 'thread',
        'item': {'type': 'mcpToolCall', 'server': 'cua_repl', 'tool': 'js'}}})
    assert agent.browser_screenshot is None and agent.browser_used


def refused_result():
    """What Chrome's browser API answered eve's standalone session, live, 2026-12-02 (plugins 26.1111)."""
    return {'content': [{'type': 'text', 'text': 'The browser access host is unavailable'},
                        {'type': 'text', 'text': '## Computer Use\n\nControl native apps and browsers.'}]}


def notify_failed(agent, result, thread='thread'):
    agent._notification({'method': 'item/completed', 'params': {'threadId': thread, 'item': {
        'id': 'open', 'type': 'mcpToolCall', 'server': 'cua_repl', 'tool': 'js',
        'status': 'failed', 'result': result}}})


def test_a_refused_browser_api_sends_browser_work_to_the_browser_app(monkeypatch):
    from eve_bridge.computer import codex_computer as cc
    monkeypatch.setattr(cc, 'browser_api_refused', False)
    agent = CodexComputerAgent(on_event=lambda e: None, ask_user=lambda q: None)
    agent.vault = SimpleNamespace(items=lambda: [])
    agent.thread_id = 'thread'
    # the API first, and what to do when it refuses, in the same instructions
    first = agent._thread_params()['developerInstructions']
    assert first == cc.INSTRUCTIONS and 'EVE_BROWSER_CAPTURE' in first
    assert "you do not stop for" in first and "cua.getApp('Google Chrome')" in first
    # not this thread's result, and another kind of failure: neither settles anything
    notify_failed(agent, refused_result(), thread='other')
    notify_failed(agent, {'content': [{'type': 'text', 'text': 'Browser is not available: chrome'}]})
    assert cc.browser_api_refused is False and agent._thread_params()['developerInstructions'] == cc.INSTRUCTIONS
    # the refusal: no picture, no evidence, and every later thread goes to the app at once
    notify_failed(agent, refused_result())
    assert cc.browser_api_refused is True
    assert agent.browser_screenshot is None and agent.ui_evidence == []
    later = CodexComputerAgent(on_event=lambda e: None, ask_user=lambda q: None)
    later.vault = SimpleNamespace(items=lambda: [])
    app = later._thread_params()['developerInstructions']
    assert app == cc.INSTRUCTIONS_BROWSER_AS_APP != cc.INSTRUCTIONS
    assert "cua.getApp('Google Chrome')" in app and 'no picture' in app
    assert 'EVE_BROWSER_CAPTURE' not in app and 'getScreenshot' not in app   # no call that needs a task tab
    assert cc.OWNER_ACTION_INSTRUCTIONS in app                               # the owner's limits are the same
    assert app.startswith(cc.INSTRUCTIONS.split(cc.OWNER_ACTION_INSTRUCTIONS)[0])


def test_browser_refusal_is_noted_once_and_only_for_its_own_words(monkeypatch, caplog):
    from eve_bridge.computer import codex_computer as cc
    monkeypatch.setattr(cc, 'browser_api_refused', False)
    with caplog.at_level('WARNING', logger='eve_bridge.computer.codex_computer'):
        assert cc.note_browser_refusal('Window: "Google", App: Google Chrome.') is False
        assert cc.browser_api_refused is False and not caplog.records
        assert cc.note_browser_refusal('The browser access host is unavailable') is True
        assert cc.note_browser_refusal('The browser access host is unavailable') is True
    assert cc.browser_api_refused is True
    assert [r.getMessage() for r in caplog.records].count(
        "codex: Chrome's browser API refused this session (no browser access host); "
        "browser work goes through the browser's own app from now on") == 1
