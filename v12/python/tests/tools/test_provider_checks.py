"""Fake CLI checks only: never contacts a provider or reads real auth files."""
import importlib.util
import json
import shlex
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('provider_checks', ROOT / 'tools/provider_checks.py')
checks = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checks)
FAKE = r'''
import argparse,json,os,sys,time,signal
from pathlib import Path
provider=Path(sys.argv[0]).name
home=os.environ.get('CODEX_HOME' if provider=='codex' else 'CLAUDE_CONFIG_DIR')
mode=Path(home).name
phase='usage' if sys.argv[1]=='app-server' else 'login' if sys.argv[1] in ('login','auth') else 'live'
# Model the documented optional positional prompt and greedy <configs...>.
# argparse owns the parsing: the fake does not just look for a sentinel flag.
if provider=='claude' and phase=='live':
 parser=argparse.ArgumentParser()
 parser.add_argument('--print',action='store_true')
 parser.add_argument('--verbose',action='store_true')
 parser.add_argument('--output-format')
 parser.add_argument('--no-session-persistence',action='store_true')
 parser.add_argument('--tools',nargs='+')
 parser.add_argument('--disable-slash-commands',action='store_true')
 parser.add_argument('--setting-sources')
 parser.add_argument('--settings')
 parser.add_argument('--strict-mcp-config',action='store_true')
 parser.add_argument('--mcp-config',nargs='+')
 parser.add_argument('prompt',nargs='?')
 parsed=parser.parse_args(sys.argv[1:])
 try:
  for value in parsed.mcp_config:
   if json.loads(value)!={'mcpServers':{}}:raise ValueError()
 except (ValueError,TypeError):
  print('Error: Invalid MCP configuration: private-path DO-NOT-PRINT',file=sys.stderr)
  sys.exit(1)
 if not parsed.prompt:
  print('error: missing required argument prompt',file=sys.stderr);sys.exit(1)
with open(os.environ['CHECK_RECORD'],'a') as f:
 f.write(json.dumps({'provider':provider,'home':home,'phase':phase,'argv':sys.argv[1:],
 'overrides':{k:os.environ[k] for k in ('OPENAI_API_KEY','ANTHROPIC_API_KEY','CLAUDE_CODE_OAUTH_TOKEN','OPENAI_BASE_URL') if k in os.environ},'cwd':os.getcwd()})+'\n')
if mode in ('hang','interrupt'):
 signal.signal(signal.SIGTERM,signal.SIG_IGN)
 pid=os.fork()
 if pid==0:
  while True: time.sleep(1)
 Path(os.environ['CHILD_PID']).write_text(str(pid))
 while True: time.sleep(1)
if phase=='usage':
 assert sys.argv[1:]==['app-server','--listen','stdio://']
 first=json.loads(sys.stdin.readline())
 assert first['id']==1 and first['method']=='initialize'
 assert first['params']['clientInfo']['name']=='baton_provider_checks'
 print(json.dumps({'method':'account/rateLimits/updated','params':{'DO-NOT-PRINT':True}}),flush=True)
 print(json.dumps({'id':99,'result':{}}),flush=True)
 print(json.dumps({'id':1,'result':{}}),flush=True)
 assert json.loads(sys.stdin.readline())['method']=='initialized'
 assert json.loads(sys.stdin.readline())=={'id':2,'method':'account/rateLimits/read'}
 if mode=='rpc-error':print(json.dumps({'id':2,'error':{'message':'DO-NOT-PRINT'}}),flush=True)
 elif mode=='rpc-malformed':print('DO-NOT-PRINT',flush=True)
 elif mode=='rpc-overflow':print('x'*1100000,flush=True)
 elif mode=='rpc-exit':sys.exit(0)
 elif mode=='rpc-timeout':
  signal.signal(signal.SIGTERM,signal.SIG_IGN)
  pid=os.fork()
  if pid==0:
   while True:time.sleep(1)
  Path(os.environ['CHILD_PID']).write_text(str(pid))
 else:
  print(json.dumps({'id':2,'result':{'rateLimitsByLimitId':{'codex':{
   'primary':{'usedPercent':20,'windowDurationMins':10080,'resetsAt':2000000000},
   'secondary':{'usedPercent':75.5,'windowDurationMins':300,'resetsAt':2000000000},
   'credits':{'balance':'DO-NOT-PRINT'}}}}}),flush=True)
 while True:time.sleep(1)
if phase=='login':
 if provider=='codex':
  print('Not logged in' if mode=='auth' else 'Logged in using ChatGPT',file=sys.stderr)
  sys.exit(1 if mode=='auth' else 0)
 print(json.dumps({'loggedIn':mode!='auth','secret':'DO-NOT-PRINT'}));sys.exit(0)
if mode=='quota':
 print(json.dumps({'type':'error','message':'usage limit reached DO-NOT-PRINT'}));sys.exit(1)
if mode=='auth':
 print('authentication failed DO-NOT-PRINT',file=sys.stderr);sys.exit(1)
if mode=='malformed':print('DO-NOT-PRINT');sys.exit(0)
if mode=='overflow':print('x'*1100000);sys.exit(0)
if provider=='claude':
 assert parsed.output_format=='stream-json' and parsed.verbose
 print(json.dumps({'type':'system','subtype':'init','session_id':mode}))
 if mode=='quota-stream':
  print(json.dumps({'type':'rate_limit_event','session_id':mode,'rate_limit_info':{'rateLimitType':'five_hour','utilization':.13,'resetsAt':2000000000,'status':'allowed'}}))
 print(json.dumps({'type':'result','subtype':'success','is_error':False,'result':'Pong! Ready.','session_id':mode}))
else:
 print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':'Pong! Ready.'}}))
 print(json.dumps({'type':'turn.completed','usage':{}}))
'''


from tests.tools import assert_provider_cli_guarded, install_provider_cli_guard as setUpModule  # noqa: E402,F401  06Q


class NoLiveProviderCli(unittest.TestCase):
    def test_every_test_here_runs_behind_refusing_provider_cli_stand_ins(self):
        """06Q: no test in this module can reach a real `claude` or `codex` login."""
        assert_provider_cli_guarded(self)


class ProviderChecks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='provider-check-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        for provider in ('codex', 'claude'):
            p = self.bin / provider
            p.write_text('#!' + sys.executable + '\n' + FAKE)
            p.chmod(0o700)
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ['PATH'],
                        HOME=str(self.root), XDG_CONFIG_HOME=str(self.root / 'configuration'), XDG_RUNTIME_DIR=str(self.root),
                        CHECK_RECORD=str(self.root / 'calls'), CHILD_PID=str(self.root / 'child'),
                        CODEX_HOME='/must-not-inherit', CLAUDE_CONFIG_DIR='/must-not-inherit',
                        OPENAI_API_KEY='DO-NOT-PRINT', ANTHROPIC_API_KEY='DO-NOT-PRINT',
                        CLAUDE_CODE_OAUTH_TOKEN='DO-NOT-PRINT', OPENAI_BASE_URL='https://wrong.invalid')
        self.env.pop('PROVIDER_CHECKS_CONFIG', None)
        # Job 049: a developer shell's selectors must never point a case at a
        # real broker root, instance registry or instances tree.
        for name in ('BATON_BROKER_ROOT', 'BATON_INSTANCES_ROOT', 'BATON_INSTANCE', 'BATON_CREDENTIAL_SOURCES'):
            self.env.pop(name, None)

    def config(self, entries):
        accounts=[]
        for provider, mode in entries:
            home=self.root / 'homes with spaces' / mode
            home.mkdir(parents=True,exist_ok=True)
            accounts.append({'provider':provider,'label':provider+' '+mode,'home':str(home),'mode':'live'})
        path=self.root / 'config with spaces $(false).json'
        path.write_text(json.dumps({'accounts':accounts}))
        return path

    def invoke(self, path=None, timeout='2', command=None):
        argv=command or [sys.executable,'-B',str(ROOT/'tools/provider_checks.py'),'--timeout',timeout]
        if path:argv += ['--config',str(path)]
        return subprocess.run(argv,env=self.env,cwd=ROOT,capture_output=True,text=True,timeout=10)

    def calls(self):
        return [json.loads(line) for line in (self.root/'calls').read_text().splitlines()]

    def test_a_quoted_tilde_is_taken_literally_and_the_printed_retry_runs_as_printed(self):
        """06I (owner): `~` is the shell's job. A quoted `~` in --config, PROVIDER_CHECKS_CONFIG or BATON_BROKER_ROOT is
        a directory called `~` where the command ran -- never HOME, even when HOME holds one. The printed retry is
        the run that works: it drops the configuration it is fixing (an inherited PROVIDER_CHECKS_CONFIG included),
        keeps the options given, and is RUN here AS PRINTED, in the same environment, to exit 0."""
        (self.root / 'brk' / 'claude-home').mkdir(parents=True)
        (self.root / 'cfg.json').write_text(json.dumps({'accounts': []}))
        self.broker('claude-main', ('.credentials.json',))          # Baton's default root holds a healthy source
        typed = self.root / 'typed'
        typed.mkdir()
        tool = str((ROOT / 'tools/provider_checks.py').resolve())
        default = str(self.root / '.config' / 'baton' / 'broker')
        shadow = self.root / 'interpreter'
        shadow.mkdir()
        (shadow / 'python3').symlink_to(sys.executable)          # `python3` as printed is this interpreter
        environ = dict(self.env, PATH=str(shadow) + os.pathsep + self.env['PATH'])
        for argv, env, said, fixed in (
                (['--config', '~/cfg.json'], {}, 'Configuration unavailable or invalid: ' + str(typed / '~' / 'cfg.json'),
                 ['env', '-u', 'PROVIDER_CHECKS_CONFIG', 'python3', tool, '--timeout', '7']),
                ([], {'PROVIDER_CHECKS_CONFIG': '~/cfg.json'}, 'Configuration unavailable or invalid: ' + str(typed / '~' / 'cfg.json'),
                 ['env', '-u', 'PROVIDER_CHECKS_CONFIG', 'python3', tool, '--timeout', '7']),
                ([], {'BATON_BROKER_ROOT': '~/brk'}, 'no broker sources under ' + str(typed / '~' / 'brk'),
                 ['env', '-u', 'PROVIDER_CHECKS_CONFIG', 'BATON_BROKER_ROOT=' + default, 'python3', tool, '--timeout', '7'])):
            with self.subTest(argv=argv, env=env):
                result = subprocess.run([sys.executable, '-B', tool, '--timeout', '7'] + argv, env=dict(environ, **env),
                                        cwd=typed, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(said, result.stderr)
                self.assertIn('a quoted ~ is taken literally', result.stderr)
                self.assertNotIn('claude-home', result.stdout + result.stderr)
                printed = result.stderr.split('Fix', 1)[1].split(': ', 1)[1].splitlines()[0]
                self.assertEqual(shlex.split(printed), fixed)
                ran = subprocess.run(['bash', '-c', printed], env=dict(environ, **env), cwd='/', capture_output=True,
                                     text=True, timeout=30)
                self.assertEqual(ran.returncode, 0, ran.stdout + ran.stderr)
                self.assertIn('discovered 1 broker sources under ~/.config/baton/broker', ran.stdout)

    def test_with_nothing_to_check_yet_the_retry_creates_the_first_source_first(self):
        """06I (owner): a printed retry is built only from what works. With no default configuration and no broker
        source to fall back on, the refusal prints the one step that creates a source -- the root and one account
        directory, logged in by broker_accounts -- then the same run; RUN here AS PRINTED (a fake provider login
        installs a fixture document), it exits 0."""
        from tests.tools import test_broker_accounts as fixtures
        tool = str((ROOT / 'tools/provider_checks.py').resolve())
        shadow = self.root / 'login-bin'
        shadow.mkdir()
        (shadow / 'python3').symlink_to(sys.executable)
        (shadow / 'claude').write_text(fixtures.FAKE_CLI)
        (shadow / 'claude').chmod(0o755)
        document = self.root / 'new-login.json'
        document.write_text(json.dumps(fixtures.claude_doc(4102444800)))
        environ = dict(self.env, PATH=str(shadow) + os.pathsep + self.env['PATH'], VAR='CLAUDE_CONFIG_DIR',
                       FILE='.credentials.json', NEWDOC=str(document), LOG=str(self.root / 'login.log'))
        default = self.root / '.config' / 'baton' / 'broker'
        for argv, env, label in ((['--config', str(self.root / 'absent.json')], {}, 'Fix: '),
                                 ([], {'BATON_BROKER_ROOT': '~/brk'}, 'Fix (the default root, by full path): '),
                                 ([], {}, 'Fix: ')):
            with self.subTest(argv=argv, env=env):
                if default.exists():
                    __import__('shutil').rmtree(self.root / '.config')
                result = subprocess.run([sys.executable, '-B', tool, '--timeout', '7'] + argv, env=dict(environ, **env),
                                        cwd=self.root, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                printed = result.stderr.split(label, 1)[1].splitlines()[0]
                steps = [shlex.split(step) for step in printed.split(' && ')]
                self.assertEqual(steps[0], ['mkdir', '-p', '-m', '700', str(default)])
                self.assertEqual(steps[1], ['mkdir', '-m', '700', str(default / 'claude-main')])
                self.assertEqual(steps[2][-2:], ['login', 'claude-main'])
                self.assertEqual(steps[3][:3], ['env', '-u', 'PROVIDER_CHECKS_CONFIG'])
                ran = subprocess.run(['bash', '-c', printed], env=dict(environ, **env), cwd='/', capture_output=True,
                                     text=True, timeout=60)
                self.assertEqual(ran.returncode, 0, printed + '\n' + ran.stdout + ran.stderr)
                self.assertIn('discovered 1 broker sources under ~/.config/baton/broker', ran.stdout)
                self.assertIn('[claude/claude-main]', ran.stdout)

    def test_an_invalid_default_configuration_is_set_aside_by_the_retry_never_reloaded(self):
        """06I review r3 (A3): the retry for a refused configuration runs without it; when the DEFAULT configuration is
        the invalid one -- selected explicitly with --config or PROVIDER_CHECKS_CONFIG, or found by default -- that run
        would load it again, so the retry first sets it aside under a new name (never deleted), then runs on the broker
        sources (created first when there are none). RUN AS PRINTED, each exits 0; the invalid file is kept beside."""
        from tests.tools import test_broker_accounts as fixtures
        tool = str((ROOT / 'tools/provider_checks.py').resolve())
        shadow = self.root / 'login-bin'
        shadow.mkdir()
        (shadow / 'python3').symlink_to(sys.executable)
        (shadow / 'claude').write_text(fixtures.FAKE_CLI)
        (shadow / 'claude').chmod(0o755)
        document = self.root / 'new-login.json'
        document.write_text(json.dumps(fixtures.claude_doc(4102444800)))
        environ = dict(self.env, PATH=str(shadow) + os.pathsep + self.env['PATH'], VAR='CLAUDE_CONFIG_DIR',
                       FILE='.credentials.json', NEWDOC=str(document), LOG=str(self.root / 'login.log'))
        default = self.root / 'configuration' / 'baton' / 'provider-checks.json'
        sources = self.root / '.config' / 'baton' / 'broker'
        for argv, env, with_source in ((['--config', str(default)], {}, True),
                                       ([], {'PROVIDER_CHECKS_CONFIG': str(default)}, True),
                                       ([], {}, True),
                                       (['--config', str(default)], {}, False)):
            with self.subTest(argv=argv, env=env, with_source=with_source):
                __import__('shutil').rmtree(self.root / 'configuration', ignore_errors=True)
                __import__('shutil').rmtree(self.root / '.config', ignore_errors=True)
                default.parent.mkdir(parents=True)
                default.write_text(json.dumps({'accounts': []}))                    # invalid: accounts must be nonempty
                if with_source:
                    self.broker('claude-main', ('.credentials.json',))
                result = subprocess.run([sys.executable, '-B', tool, '--timeout', '7'] + argv, env=dict(environ, **env),
                                        cwd=self.root, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn('Configuration unavailable or invalid: ' + str(default), result.stderr)
                printed = result.stderr.split(' Fix: ', 1)[1].splitlines()[0]
                steps = [shlex.split(step) for step in printed.split(' && ')]
                aside = steps[0][-1]
                self.assertEqual(steps[1], ['mv', '-T', str(default), aside])
                self.assertEqual(len(steps), 3 if with_source else 6)
                ran = subprocess.run(['bash', '-c', printed], env=dict(environ, **env), cwd='/', capture_output=True,
                                     text=True, timeout=60)
                self.assertEqual(ran.returncode, 0, printed + '\n' + ran.stdout + ran.stderr)
                self.assertIn('discovered 1 broker sources under ~/.config/baton/broker', ran.stdout)
                self.assertFalse(default.exists())
                self.assertEqual(json.loads(Path(aside).read_text()), {'accounts': []})
                self.assertTrue(sources.is_dir())

    def test_typed_paths_are_resolved_once_by_their_real_path(self):
        """06I review r2 (owner rule: realpath at entry, never lexical): `hop/../example/instance.json`, `hop` a link
        to `deep/sub`, is `deep/example/instance.json` -- what is read and what is printed."""
        (self.root / 'deep' / 'sub').mkdir(parents=True)
        (self.root / 'deep' / 'example').mkdir()
        (self.root / 'hop').symlink_to(self.root / 'deep' / 'sub')
        (self.root / 'deep' / 'example' / 'instance.json').write_text('{}')
        (self.root / 'example').mkdir()
        (self.root / 'example' / 'instance.json').write_text('{}')     # the lexical reading, which must not be used
        tool = str((ROOT / 'tools/provider_checks.py').resolve())
        for argv, env in ((['--instance', 'hop/../example/instance.json'], {}),
                          ([], {'BATON_INSTANCE': 'hop/../example/instance.json'})):
            with self.subTest(argv=argv, env=env):
                result = subprocess.run([sys.executable, '-B', tool, '--timeout', '7'] + argv, env=dict(self.env, **env),
                                        cwd=self.root, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn('instance ' + str(self.root / 'deep' / 'example' / 'instance.json'), result.stderr)
                self.assertNotIn(str(self.root / 'example' / 'instance.json') + ' ', result.stderr)

    def test_a_configured_home_is_never_tilde_expanded(self):
        """06I (owner): a `home` in the configuration is an absolute path; one holding `~` is refused, naming the
        home directory to write instead, and is never read as HOME's."""
        (self.root / '.claude').mkdir()
        for home in ('~/.claude', '/x/~/y'):
            with self.subTest(home=home):
                path = self.root / 'tilde.json'
                path.write_text(json.dumps({'accounts': [{'provider': 'claude', 'label': 'c', 'home': home}]}))
                result = self.invoke(path)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn("home '" + home + "' holds a ~, which Baton never expands; write the full path (your home "
                              "directory is " + str(self.root) + ")", result.stderr)
                self.assertFalse((self.root / 'calls').exists())
        link = self.root / 'link'
        link.symlink_to(self.root / '.claude')
        self.assertEqual(checks.location(str(link)), str(self.root / '.claude'))     # a home by its real path

    def test_retired_just_recipes_name_the_installed_commands(self):
        """04S (owner 2026-12-15): `just provider-checks` and `just broker-accounts` are retired."""
        just=shutil.which('just')
        self.assertIsNotNone(just, 'just is required to verify the real recipe')
        for recipe,named in (('provider-checks',['account check --instance']),
                             ('broker-accounts',['account list --instance','account login','account refresh'])):
            result=self.invoke(command=[just,'--justfile',str(ROOT.parent/'justfile'),recipe,'status'])
            self.assertNotEqual(result.returncode,0,recipe)
            for words in named:
                self.assertIn('baton-v12-stack '+words,result.stderr,recipe)
        self.assertIn('tools/provider_checks.py --live',self.invoke(
            command=[just,'--justfile',str(ROOT.parent/'justfile'),'provider-checks']).stderr)

    def test_aggregate_entrypoint_spaces_and_environment(self):
        path=self.config([('codex','good'),('claude','good')])
        result=self.invoke(path,timeout='2')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('4 checks, 0 failed',result.stdout)
        calls=self.calls();self.assertEqual(len(calls),5)
        for call in calls:
            self.assertIn('homes with spaces',call['home'])
            self.assertEqual(call['overrides'],{})
            self.assertNotEqual(call['cwd'],str(ROOT))
        self.assertIn('--ignore-user-config',calls[1]['argv'])
        self.assertIn('--no-session-persistence',calls[4]['argv'])
        self.assertNotIn('DO-NOT-PRINT',result.stdout+result.stderr)

    def test_mixed_outcomes_continue_and_do_not_expose_diagnostics(self):
        p=self.config([('codex','quota'),('claude','auth'),('codex','malformed'),('claude','good')])
        result=self.invoke(p)
        self.assertEqual(result.returncode,1)
        for word in ('usage-limited','not-logged-in','authentication-error','inconclusive','[claude/claude good] source ~/homes with spaces/good (interactive home, live check)\n  login: ok; live: ok'):
            self.assertIn(word,result.stdout)
        # 06Q: the provider's own not-logged-in verdict names this home's exact login command.
        auth=self.root/'homes with spaces'/'auth'
        self.assertIn("login: not-logged-in; live: authentication-error\n  fix: `CLAUDE_CONFIG_DIR="+shlex.quote(str(auth))+" claude auth login`",result.stdout)
        self.assertEqual(len(self.calls()),10)
        self.assertNotIn('DO-NOT-PRINT',result.stdout+result.stderr)

    def test_default_locator_and_default_homes_ignore_inherited_homes(self):
        for name in ('.codex','.claude'):(self.root/name).mkdir()
        p=Path(self.env['XDG_CONFIG_HOME'])/'baton/provider-checks.json'
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps({'accounts':[{'provider':v,'label':v} for v in ('codex','claude')]}))
        # Job 043: without the opt-in, the interactive homes are read for timing only.
        self.assertIn('interactive home, timing only',self.invoke().stdout)
        self.assertFalse((self.root/'calls').exists())
        self.assertEqual(self.invoke(command=[sys.executable,'-B',str(ROOT/'tools/provider_checks.py'),'--timeout','2','--live']).returncode,0)
        self.assertEqual({c['home'] for c in self.calls()},{str(self.root/'.codex'),str(self.root/'.claude')})
        with patch.dict(os.environ,self.env,clear=True):
            before=dict(os.environ);checks.child_environment('codex','/selected');self.assertEqual(dict(os.environ),before)

    def test_missing_and_invalid_config_fail_before_any_cli(self):
        self.assertEqual(self.invoke().returncode,2)
        p=self.root/'bad.json'
        for doc in ({'accounts':[]},{'accounts':[{'provider':'other','label':'bad'}]}, {'accounts':[{'provider':'codex','label':'ok','home':'relative'}]}):
            p.write_text(json.dumps(doc));self.assertEqual(self.invoke(p).returncode,2)
        self.assertFalse((self.root/'calls').exists())

    def test_missing_cli_and_home_continue(self):
        p=self.config([('codex','good'),('claude','good')])
        self.env['PATH']=str(self.bin)
        (self.bin/'codex').unlink()
        result=self.invoke(p)
        self.assertEqual(result.returncode,1)
        self.assertIn('missing-cli',result.stdout)
        self.assertIn('[claude/claude good] source ~/homes with spaces/good (interactive home, live check)\n  login: ok; live: ok',result.stdout)
        doc=json.loads(p.read_text());doc['accounts'][0]['home']=str(self.root/'absent');p.write_text(json.dumps(doc))
        self.assertIn('missing-home',self.invoke(p).stdout)

    def child_stopped(self):
        pid=int((self.root/'child').read_text())
        for _ in range(50):
            status=Path(f'/proc/{pid}/stat')
            if not status.exists() or status.read_text().split()[2]=='Z':return
            time.sleep(.02)
        self.fail('fake descendant survived check cleanup')

    def test_timeout_cleans_process_group_and_continues(self):
        result=self.invoke(self.config([('codex','hang'),('claude','good')]),timeout='.2')
        self.assertEqual(result.returncode,1)
        self.assertIn('timeout',result.stdout)
        self.assertIn('[claude/claude good] source ~/homes with spaces/good (interactive home, live check)\n  login: ok; live: ok',result.stdout)
        self.child_stopped()

    def test_sigterm_cleans_process_group(self):
        p=self.config([('codex','interrupt')])
        proc=subprocess.Popen([sys.executable,'-B',str(ROOT/'tools/provider_checks.py'),'--config',str(p)],env=self.env,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            deadline=time.monotonic()+3
            while not (self.root/'child').exists() and time.monotonic()<deadline:time.sleep(.02)
            self.assertTrue((self.root/'child').exists())
            proc.send_signal(signal.SIGTERM)
            out,err=proc.communicate(timeout=3)
            self.assertEqual(proc.returncode,130,err)
            self.child_stopped()
        finally:
            if proc.poll() is None:proc.kill();proc.wait()
            proc.stdout.close();proc.stderr.close()

    def test_claude_variadic_parser_rejects_old_vector_accepts_delimited_prompt(self):
        path = self.config([('claude', 'good')])
        home = json.loads(path.read_text())['accounts'][0]['home']
        with patch.dict(os.environ, self.env, clear=True):
            env = checks.child_environment('claude', home)
        corrected = checks.commands('claude')[1]
        old = corrected.copy()
        old.remove('--')
        rejected = checks.run(old, env, str(self.root), 2)
        self.assertEqual(rejected[0], 1)
        self.assertIn('Invalid MCP configuration', rejected[2])
        self.assertTrue(checks.classify('claude', 'live', rejected).startswith('invocation-error (MCP config;'))
        accepted = checks.run(corrected, env, str(self.root), 2)
        self.assertEqual(checks.classify('claude', 'live', accepted), 'ok')
        call = self.calls()[-1]
        self.assertEqual(call['argv'][-2:], ['--', checks.PROMPT])

    def test_safe_local_invocation_diagnostics_and_unknown_exit(self):
        cases = [
            ('Error: Invalid MCP configuration: DO-NOT-PRINT', 'MCP config'),
            ('--mcp-config validation failed: DO-NOT-PRINT', 'MCP config'),
            ('Error: Invalid JSON provided to --settings DO-NOT-PRINT', 'settings'),
            ("error: unknown option 'DO-NOT-PRINT'", 'CLI options'),
        ]
        for diagnostic, category in cases:
            with self.subTest(category=category):
                verdict = checks.classify('claude', 'live', (1, '', diagnostic, None))
                self.assertIn('invocation-error (' + category, verdict)
                self.assertIn('docs/PROVIDER-CHECKS.md', verdict)
                self.assertNotIn('DO-NOT-PRINT', verdict)
        result = checks.classify('claude', 'live', (7, '', 'DO-NOT-PRINT unknown failure', None))
        self.assertIn('exit=7', result)
        self.assertNotIn('DO-NOT-PRINT', result)
        # A successful model response quoting an error is not a parser failure.
        out = json.dumps({'type':'result','subtype':'success','is_error':False,
                          'result':'unknown option: this is only text'})
        self.assertEqual(checks.classify('claude', 'live', (0, out, '', None)), 'ok')

    def test_usage_rpc_and_missing_claude_windows(self):
        result = self.invoke(self.config([('codex', 'good'), ('claude', 'good')]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Session: 24.5% remaining; resets 2033-05-18 03:33:20 UTC', result.stdout)
        self.assertIn('Weekly: 80% remaining', result.stdout)
        self.assertRegex(result.stdout, r'Report completed: \d{4}-\d\d-\d\d \d\d:\d\d:\d\d UTC')
        self.assertNotIn('unavailable', result.stdout)
        self.assertNotIn('credits', result.stdout)
        self.assertEqual(result.stdout.count('Report completed:'), 1)
        self.assertTrue(result.stdout.splitlines()[-1].startswith('Report completed:'))
        self.assertNotIn('Observed:', result.stdout)
        for field in ('remaining=', 'window_minutes=', 'source=', 'status=', 'unknown'):
            self.assertNotIn(field, result.stdout)
        self.assertEqual([c['phase'] for c in self.calls()], ['login', 'live', 'usage', 'login', 'live'])
        self.assertNotIn('DO-NOT-PRINT', result.stdout + result.stderr)

    def test_usage_failures_are_unknown_not_login_failures(self):
        for mode, status in [('rpc-error', 'provider rejected the usage query'), ('rpc-malformed', 'invalid or interrupted provider response'),
                             ('rpc-exit', 'provider returned no usage response'), ('rpc-overflow', 'provider response exceeded the size limit'),
                             ('rpc-timeout', 'provider query timed out')]:
            with self.subTest(mode=mode):
                result = self.invoke(self.config([('codex', mode)]), timeout='.3')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn('Usage unavailable:', result.stdout)
                self.assertNotIn(status, result.stdout)
                self.assertNotIn('Session:', result.stdout)
                self.assertNotIn('Weekly:', result.stdout)
                self.assertIn('2 checks, 0 failed', result.stdout)
                self.assertNotIn('DO-NOT-PRINT', result.stdout + result.stderr)
        self.child_stopped()

    def test_claude_collects_from_existing_live_process_only(self):
        result = self.invoke(self.config([('claude', 'quota-stream'), ('claude', 'good')]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Session: 87% remaining; resets 2033-05-18 03:33:20 UTC', result.stdout)
        self.assertNotIn('Weekly:', result.stdout)
        self.assertIn('[claude/claude good] source ~/homes with spaces/good (interactive home, live check)\n  login: ok; live: ok\n2 accounts', result.stdout)
        self.assertEqual([c['phase'] for c in self.calls()], ['login', 'live', 'login', 'live'])
        self.assertTrue(all(c['overrides'] == {} for c in self.calls()))

    def test_an_unsuccessful_stream_without_a_terminal_result_is_still_classified(self):
        """R1: a recognized diagnostic on stdout must not be lost.

        `claude_events` answers no unique terminal result for an error-only
        stream AND for conflicting results. Both stay unsuccessful; what this
        case adds is that the provider's own diagnostic is still categorized,
        and that an unknown one stays unclassified without disclosure.
        """
        def live(code, out, err=''):
            return checks.classify('claude', 'live', (code, out, err, None))

        def error(message):
            return json.dumps({'type': 'error', 'message': message})

        self.assertEqual(live(1, error('usage limit reached')), 'usage-limited')
        self.assertEqual(live(1, error('authentication failed')),
                         'authentication-error')
        self.assertEqual(live(1, '', 'authentication failed'),
                         'authentication-error')
        # AN UNKNOWN DIAGNOSTIC STAYS UNCLASSIFIED AND STAYS PRIVATE.
        unknown = live(1, error('DO-NOT-PRINT strange trouble'))
        self.assertTrue(unknown.startswith('failed (unclassified; exit=1'),
                        unknown)
        for secret in ('DO-NOT-PRINT', 'strange', 'trouble'):
            self.assertNotIn(secret, unknown)
        # QUOTA NEVER MANUFACTURES SUCCESS: a zero exit with no unique terminal
        # result is inconclusive, whatever the stream says.
        self.assertEqual(live(0, error('usage limit reached')), 'inconclusive')
        self.assertEqual(live(0, ''), 'inconclusive')
        # CONFLICTING TERMINAL RESULTS: unsuccessful, and still classified.
        terminal = {'type': 'result', 'subtype': 'success', 'is_error': False,
                    'result': 'pong', 'session_id': 'one'}
        both = '\n'.join(json.dumps(one) for one in (terminal, terminal))
        self.assertEqual(live(0, both), 'inconclusive')
        self.assertEqual(live(1, both + '\n' + error('usage limit reached')),
                         'usage-limited')

    def test_a_claude_quota_stream_is_classified_through_the_fake_cli(self):
        """The same correction end to end, through the existing fake mode.

        The fake's `quota` mode writes the structured stdout error and exits 1,
        which is exactly the shape R1 reproduced; the mixed-outcome case above
        only ever drove that mode for Codex.
        """
        result = self.invoke(self.config([('claude', 'quota')]))
        self.assertEqual(result.returncode, 1)
        self.assertIn('usage-limited', result.stdout)
        self.assertIn('login: ok', result.stdout)
        self.assertNotIn('DO-NOT-PRINT', result.stdout + result.stderr)

    def test_claude_sparse_stream_validation_and_attribution(self):
        terminal = {'type': 'result', 'subtype': 'success', 'is_error': False, 'result': 'pong', 'session_id': 'one'}
        def event(kind='five_hour', used=.13, reset=200, session='one'):
            return {'type': 'rate_limit_event', 'session_id': session,
                    'rate_limit_info': {'rateLimitType': kind, 'utilization': used, 'resetsAt': reset, 'status': 'allowed'}}
        def sample(events, end=terminal, code=0, status=None):
            return (code, '\n'.join(json.dumps(e) for e in events + ([end] if end is not None else [])), '', status)
        def quota(events, **kw):
            return checks.claude_allowance(sample(events, **kw), 100)
        self.assertAlmostEqual(quota([event(), event('seven_day', .58)])['weekly']['remaining'], 42)
        for used, expected in [(0, 100), (1, 0), (.5, 50)]:
            self.assertEqual(quota([event(used=used)])['session']['remaining'], expected)
        for used in [None, True, '0.13', -.1, 1.1, float('nan'), float('inf'), 10**400]:
            self.assertIsNone(quota([event(used=used)])['session']['remaining'])
        for reset in [None, True, '200', -1, float('inf')]:
            self.assertIsNone(quota([event(reset=reset)])['session']['reset'])
        self.assertIsNone(quota([event(reset=100)])['session']['remaining'])
        for kind in ['seven_day_opus', 'seven_day_sonnet', 'overage', 'other', None, []]:
            self.assertTrue(all(w['remaining'] is None for w in quota([event(kind)]).values()))
        for events, end in [([event(session='other')], terminal), ([event(session=None)], terminal),
                            ([event()], dict(terminal, session_id='')), ([event()], None),
                            ([event(), terminal], terminal),
                            ([event(), {'type':'system','subtype':'init','session_id':'other'}], terminal)]:
            self.assertTrue(all(w['remaining'] is None for w in quota(events, end=end).values()))
        self.assertEqual(quota([event(), event()])['session']['remaining'], 87)
        self.assertIsNone(quota([event(), event(used=.5)])['session']['remaining'])
        self.assertEqual(quota([event(), event(used=.5), event('seven_day', .5)])['weekly']['remaining'], 50)
        for status in ['timeout', 'output-limit']:
            self.assertIsNone(quota([event()], status=status)['session']['remaining'])
        for raw in ['bad', '[]', '{"type":"result"}\nbad']:
            self.assertIsNone(checks.claude_allowance((0, raw, '', None), 100)['session']['remaining'])
        # Missing/malformed quota cannot corrupt a valid terminal verdict.
        self.assertEqual(checks.classify('claude', 'live', sample([event(used='bad')])), 'ok')
        self.assertEqual(checks.classify('claude', 'live', sample([event()], end=None)), 'inconclusive')
        self.assertEqual(checks.classify('claude', 'live', sample([event(), terminal])), 'inconclusive')
        self.assertNotEqual(checks.classify('claude', 'live', sample([event()], code=1)), 'ok')
        failed = dict(terminal, subtype='error_during_execution', is_error=True, result='authentication failed')
        self.assertEqual(checks.classify('claude', 'live', sample([event()], end=failed)), 'authentication-error')
        # Current CLIs report utilization per window under unifiedWindows (observed 2026-12-12).
        unified = {'type':'rate_limit_event','session_id':'one','rate_limit_info':{'status':'allowed','rateLimitType':'five_hour','resetsAt':2000000000,
                   'unifiedWindows':{'five_hour':{'utilization':.1,'resetsAt':2000000000},'seven_day':{'utilization':.4,'resetsAt':2000003600},'other':{'utilization':.9}}}}
        windows = quota([unified])
        self.assertEqual((windows['session']['remaining'], windows['weekly']['remaining']), (90.0, 60.0))
        bad = {'type':'rate_limit_event','session_id':'one','rate_limit_info':{'unifiedWindows':{'seven_day':{'utilization':'bad'}}}}
        self.assertIsNone(quota([bad])['weekly']['remaining'])

    def test_compact_partial_missing_and_stale_usage_rendering(self):
        result = {'rateLimits': {'secondary': {'usedPercent': 52, 'windowDurationMins': 10080, 'resetsAt': 2000000000}}}
        lines = checks.render_usage(checks.allowance(result, 100), 100)
        self.assertEqual(lines, ['Weekly: 48% remaining; resets 2033-05-18 03:33:20 UTC'])
        self.assertEqual(checks.render_usage(checks.allowance({}, 100), 100),
                         [])
        stale = checks.render_usage(checks.allowance(result, 2000000001), 2000000001)
        self.assertEqual(stale, [])
        result['rateLimits']['secondary']['usedPercent'] = None
        self.assertEqual(checks.render_usage(checks.allowance(result, 100), 100), [])
        result['rateLimits']['secondary']['usedPercent'] = 52
        result['rateLimits']['secondary']['resetsAt'] = None
        self.assertIn('Weekly: 48% remaining; reset not reported', checks.render_usage(checks.allowance(result, 100), 100))

    def test_usage_window_validation_and_bucket_selection(self):
        def read(primary, secondary=None, **extra):
            return checks.allowance({'rateLimits': {'primary': primary, 'secondary': secondary}, **extra}, 100)
        def window(used=25, minutes=300, reset=200):
            return {'usedPercent': used, 'windowDurationMins': minutes, 'resetsAt': reset}
        for used, expected in [(0, 100), (100, 0), (25.5, 74.5)]:
            self.assertEqual(read(window(used))['session']['remaining'], expected)
        for used in [None, True, '20', -1, 101, float('nan'), float('inf'), 10**400]:
            self.assertIsNone(read(window(used))['session']['remaining'])
        for minutes in [None, True, '300', 0, -1, 1440, 10079]:
            result = read(window(minutes=minutes))
            self.assertTrue(all(v['remaining'] is None for v in result.values()))
        for reset in [None, True, '200', -1, float('nan'), float('inf'), 10**400]:
            result = read(window(reset=reset))['session']
            self.assertIsNone(result['reset'])
            self.assertEqual(result['remaining'], 75)
        for reset in [0, 99, 100]:
            result = read(window(reset=reset))['session']
            self.assertIsNone(result['remaining'])
            self.assertEqual(result['reason'], 'stale-reset')
        result = read(window(), window(minutes=60))['session']
        self.assertIsNone(result['remaining'])
        self.assertEqual(result['reason'], 'ambiguous-windows')
        self.assertEqual(read(window(minutes=10080), window())['weekly']['remaining'], 75)
        for buckets in [{}, [], {'other': {'primary': window()}}]:
            self.assertIsNone(read(window(), rateLimitsByLimitId=buckets)['session']['remaining'])
        self.assertEqual(read(window(), rateLimitsByLimitId=None)['session']['remaining'], 75)
        for doc in [None, {}, {'rateLimits': {'credits': {'balance': 500}}},
                    {'rateLimits': {'limitId': 'other', 'primary': window()}}]:
            self.assertTrue(all(v['remaining'] is None for v in checks.allowance(doc, 100).values()))

    def test_output_limit_and_ambiguous_zero_exit(self):
        result=self.invoke(self.config([('claude','overflow')]))
        self.assertEqual(result.returncode,1)
        self.assertIn('output-limit',result.stdout)
        self.assertEqual(checks.classify('codex','live',(0,'{"type":"turn.completed"}','',None)),'inconclusive')
        self.assertEqual(checks.classify('claude','live',(0,'{"type":"result","subtype":"success","is_error":false,"result":""}','',None)),'inconclusive')


    def write_credentials(self, mode):
        """Fixture credentials holding token-shaped strings that must never be echoed."""
        homes=self.root/'homes with spaces'
        stamp=1767225600  # 2026-01-01T00:00:00Z
        (homes/'good').mkdir(parents=True,exist_ok=True)
        (homes/'good'/'.credentials.json').write_text(json.dumps({'claudeAiOauth':{'accessToken':'sk-ant-oat-SECRET-ACCESS','refreshToken':'sk-ant-ort-SECRET-REFRESH','expiresAt':1767232800000,'scopes':['user:inference']}}))
        (homes/'good'/'auth.json').write_text(json.dumps({'OPENAI_API_KEY':'sk-SECRET-KEY','tokens':{'access_token':'SECRET-ACCESS','refresh_token':'SECRET-REFRESH','id_token':'SECRET-ID','account_id':'SECRET-ACCOUNT'},'last_refresh':'2026-01-01T00:30:00.123456Z'}))
        for name in ('.credentials.json','auth.json'):os.utime(homes/'good'/name,(stamp,stamp))

    def test_live_check_shows_no_access_token_timing_and_never_echoes_token_values(self):
        """06Q: the access token's age or expiry (refreshed automatically at next
        use) is never reported; a live check's own `login:` verdict is the login state."""
        path=self.config([('codex','good'),('claude','good')])
        self.write_credentials('good')
        result=self.invoke(path)
        self.assertEqual(result.returncode,0,result.stderr)
        # Real clock: the fixture access token is long expired, and that is not said.
        self.assertNotIn('saved login',result.stdout)
        for word in ('EXPIRED','expires','age ','Token:','CHANGED'):
            self.assertNotIn(word,result.stdout)
        for secret in ('SECRET','sk-ant','sk-','refresh_token','accessToken'):
            self.assertNotIn(secret,result.stdout+result.stderr)

    def test_timing_only_broker_account_launches_no_cli(self):
        """Job 03B: a broker source must have exactly one refresher, so a
        `timing` account reads the saved login only and never starts a CLI."""
        self.write_credentials('good')
        home=self.root/'homes with spaces'/'good'
        path=self.root/'timing.json'
        path.write_text(json.dumps({'accounts':[{'provider':'claude','label':'claude broker','home':str(home),'mode':'timing'},
                                                {'provider':'codex','label':'codex broker','home':str(home),'mode':'timing'}]}))
        result=self.invoke(path)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertFalse((self.root/'calls').exists() and (self.root/'calls').read_text().strip(), 'a timing account launched a CLI')
        self.assertIn('[claude/claude broker] source ~/homes with spaces/good (interactive home, timing only)',result.stdout)
        self.assertEqual(sum(line.strip()=='saved login present' for line in result.stdout.splitlines()),2)
        self.assertIn('2 accounts, 2 checks, 0 failed',result.stdout)
        for secret in ('SECRET','sk-'):
            self.assertNotIn(secret,result.stdout+result.stderr)
        # A missing login is a failure with the provider's own login command for this home.
        path.write_text(json.dumps({'accounts':[{'provider':'claude','label':'gone','home':str(self.root/'absent'),'mode':'timing'}]}))
        result=self.invoke(path)
        self.assertEqual(result.returncode,1)
        self.assertIn("  LOGIN REQUIRED (no saved login); fix: `CLAUDE_CONFIG_DIR="+shlex.quote(str(self.root/'absent'))+" claude auth login`",result.stdout)
        # Unknown modes are refused.
        path.write_text(json.dumps({'accounts':[{'provider':'claude','label':'x','mode':'refresh'}]}))
        self.assertEqual(self.invoke(path).returncode,2)

    def broker(self, name, files=()):
        """A fake broker source with fixture (never real) credentials."""
        source=Path(self.env.get('BATON_BROKER_ROOT') or self.root/'.config/baton/broker')/name
        source.mkdir(parents=True)
        for file in files:
            (source/file).write_text(json.dumps({'claudeAiOauth':{'accessToken':'sk-ant-oat-SECRET','refreshToken':'sk-ant-ort-SECRET','expiresAt':4102444800000}} if file=='.credentials.json'
                                                else {'tokens':{'access_token':'SECRET-ACCESS','refresh_token':'SECRET-REFRESH'},'last_refresh':'2026-01-01T00:30:00Z'}))
        return source

    def test_043_no_config_discovers_broker_sources_timing_only_with_paths(self):
        self.broker('codex-pushcoin',('auth.json',))
        self.broker('claude-main',('.credentials.json',))
        self.broker('work',('auth.json',))            # provider from the file inside
        self.broker('mystery')                          # not inferable: skipped by name
        (self.root/'.codex').mkdir()                    # an interactive home is never discovered
        result=self.invoke()
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        out=result.stdout
        self.assertIn('no config: discovered 3 broker sources under ~/.config/baton/broker',out)
        for provider,label in (('codex','codex-pushcoin'),('claude','claude-main'),('codex','work')):
            line=f'[{provider}/{label}] source ~/.config/baton/broker/{label} (broker, timing only)'
            self.assertEqual(out.count(line),1,out)
        self.assertIn("skipped broker source 'mystery'",out)
        self.assertNotIn('.codex',out)
        self.assertEqual(sum(l.strip()=='saved login present' for l in out.splitlines()),3)
        self.assertIn('3 accounts, 3 checks, 0 failed',out)
        self.assertFalse((self.root/'calls').exists(),'a broker source launched a CLI')
        for secret in ('SECRET','sk-'):self.assertNotIn(secret,out+result.stderr)

    def test_043_live_is_opt_in_and_never_reaches_a_broker_source(self):
        source=self.broker('claude-main',('.credentials.json',))
        live=self.root/'homes with spaces'/'good';live.mkdir(parents=True)
        path=self.root/'mixed.json'
        path.write_text(json.dumps({'accounts':[{'provider':'claude','label':'interactive','home':str(live)},
                                                {'provider':'claude','label':'broker','home':str(source),'mode':'live'}]}))
        result=self.invoke(path)
        self.assertIn('config: ~/mixed.json',result.stdout)
        self.assertIn('[claude/interactive] source ~/homes with spaces/good (interactive home, timing only)',result.stdout)
        self.assertIn('[claude/broker] source ~/.config/baton/broker/claude-main (broker, timing only)',result.stdout)
        self.assertFalse((self.root/'calls').exists())
        result=self.invoke(command=[sys.executable,'-B',str(ROOT/'tools/provider_checks.py'),'--timeout','2','--live','--config',str(path)])
        self.assertIn('[claude/interactive] source ~/homes with spaces/good (interactive home, live check)\n  login: ok; live: ok',result.stdout)
        self.assertIn('(broker, timing only)',result.stdout)
        self.assertEqual({call['home'] for call in self.calls()},{str(live)})

    def test_043_a_home_under_BATON_BROKER_ROOT_or_with_broker_markers_is_never_live(self):
        self.env['BATON_BROKER_ROOT']=str(self.root/'elsewhere broker')
        source=self.broker('claude-main',('.credentials.json',))
        marked=self.root/'homes with spaces'/'marked';marked.mkdir(parents=True)
        (marked/'auth.json').write_text(json.dumps({'last_refresh':'2026-01-01T00:30:00Z'}))
        (marked/'auth.json.broker-lock').write_text('')
        path=self.root/'live.json'
        path.write_text(json.dumps({'accounts':[{'provider':'claude','label':'rooted','home':str(source),'mode':'live'},
                                                {'provider':'codex','label':'marked','home':str(marked),'mode':'live'}]}))
        result=self.invoke(command=[sys.executable,'-B',str(ROOT/'tools/provider_checks.py'),'--timeout','2','--live','--config',str(path)])
        self.assertFalse((self.root/'calls').exists(),'a broker source launched a CLI')
        self.assertIn('[claude/rooted] source ~/elsewhere broker/claude-main (broker, timing only)',result.stdout)
        self.assertIn('[codex/marked] source ~/homes with spaces/marked (broker, timing only)',result.stdout)
        # Discovery lists the same root.
        result=self.invoke()
        self.assertIn('no config: discovered 1 broker sources under ~/elsewhere broker',result.stdout)
        self.assertIn('[claude/claude-main] source ~/elsewhere broker/claude-main (broker, timing only)',result.stdout)
        self.assertFalse((self.root/'calls').exists())

    def test_043_missing_broker_directory_and_missing_source(self):
        result=self.invoke()
        self.assertEqual(result.returncode,2)
        self.assertIn('no broker sources under ~/.config/baton/broker',result.stderr)
        self.broker('codex-empty')
        result=self.invoke()
        self.assertEqual(result.returncode,1)
        self.assertIn('[codex/codex-empty] source ~/.config/baton/broker/codex-empty (broker, timing only)\n'
                      "  LOGIN REQUIRED (no saved login); fix: `"+shlex.join([sys.executable,str((ROOT/'tools/broker_accounts.py').resolve()),
                      '--root',str(self.root/'.config/baton/broker'),'login','codex-empty'])+"`",result.stdout)
        # Item 2: a surviving in-flight marker is the broker's own RELOGIN verdict, not success.
        source=self.broker('claude-marked',('.credentials.json',))
        (source/'.credentials.json.broker-inflight').write_text('')
        result=self.invoke()
        self.assertEqual(result.returncode,1)
        self.assertIn('  LOGIN REQUIRED (in-flight marker present (RELOGIN)); fix: `',result.stdout)
        self.assertFalse((self.root/'calls').exists())

    def test_one_long_term_login_decision_and_one_runnable_fix(self):
        """06Q: `Account.login_state` is the one decision; `login_fix` the one absolute, quoted command.
        LOGIN REQUIRED only for an established lapse; an unreadable login is said with its fix."""
        Account=checks.broker_accounts.Account
        home=self.root/'home with space';home.mkdir()
        claude,codex=Account(home,'claude'),Account(home,'codex')
        self.assertEqual(claude.login_state(),('required','no saved login'))
        (home/'.credentials.json').write_text('{not json SECRET')
        (home/'auth.json').write_text(json.dumps({'tokens':{'access_token':'SECRET'}}))
        self.assertEqual(claude.login_state(),('unreadable','not valid JSON'))
        self.assertEqual(codex.login_state(),('required','no refresh token'))
        self.assertEqual(codex.login_words(broker=False)[1],
                         "LOGIN REQUIRED (no refresh token); fix: `CODEX_HOME="+shlex.quote(str(home))+" codex login --device-auth`")
        # Unparseable broker login: replaced only on explicit --force, through this instance.
        selector=self.root/'inst dir'/'instance.json'
        self.assertEqual(claude.login_words(selector=selector)[1],
                         "cannot read saved login: not valid JSON; fix: `"
                         +shlex.join(['baton-v12-stack','account','login','home with space','--instance',str(selector),
                                      '--broker-root',str(self.root),'--force'])+"`")
        # A Codex API key alone is a login for an interactive home only; the broker refuses it.
        (home/'auth.json').write_text(json.dumps({'OPENAI_API_KEY':'sk-SECRET'}))
        self.assertEqual(codex.login_state(broker=False),(None,None))
        self.assertEqual(codex.login_state()[0],'required')
        self.assertIn('API key only',codex.login_state()[1])
        # A present refresh token is present, whatever the access token's expiry.
        (home/'.credentials.json').write_text(json.dumps({'claudeAiOauth':{'accessToken':'SECRET','refreshToken':'SECRET-R','expiresAt':1}}))
        self.assertEqual(claude.login_words(),(None,'saved login present'))
        if os.geteuid()!=0:
            # Permission denied is not a lapse: its fix is the modes, never a login.
            os.chmod(home/'.credentials.json',0)
            state,words=claude.login_words(selector=selector)
            self.assertEqual(state,'unreadable')
            self.assertEqual(words,"cannot read saved login: cannot inspect "+str(home/'.credentials.json')+": Permission denied; fix: `chmod 700 "+shlex.quote(str(home))
                             +" && chmod 600 "+shlex.quote(str(home/'.credentials.json'))+"`")
            os.chmod(home/'.credentials.json',0o600)
        # A recorded invalid_grant is a known lapse.
        (home/'.credentials.json.broker-relogin').write_text('invalid_grant\n')
        self.assertEqual(claude.login_state(),('required','refresh refused with invalid_grant'))
        # A broker source whose name has no provider prefix is renamed first, so `login` finds it.
        fix=Account(home,'claude').login_fix('required')
        target=shlex.quote(str(self.root/'claude-home with space'))
        self.assertTrue(fix.startswith('fix: `test ! -e '+target+' && test ! -L '+target+' && mv -T '+shlex.quote(str(home))+' '+target+' && '),fix)
        self.assertNotIn('SECRET',repr([one.login_words(broker=b) for one in (claude,codex) for b in (True,False)]))

    def test_a_check_naming_another_provider_than_the_prefix_is_refused_without_a_fix(self):
        """06Q review r3: a configured codex check of broker account `claude-a` with a malformed
        auth.json is PROVIDER MISMATCH with no command, and fails; nothing is launched."""
        source=self.broker('claude-a',('.credentials.json',))
        (source/'auth.json').write_text('{bad')
        path=self.root/'mismatch.json'
        path.write_text(json.dumps({'accounts':[{'provider':'codex','label':'x','home':str(source),'mode':'timing'}]}))
        result=self.invoke(path)
        self.assertEqual(result.returncode,1,result.stdout+result.stderr)
        self.assertIn('  PROVIDER MISMATCH (checked as codex but claude-a is a claude account; its auth.json is not '
                      "this account's login); no fix command: name provider claude for "+str(source),result.stdout)
        self.assertNotIn('--force',result.stdout)
        self.assertFalse((self.root/'calls').exists())

    def test_account_login_is_named_only_for_this_instances_own_root(self):
        """06Q: `account login --instance` resolves the name in that instance's root, so a
        configured broker home of another root gets its own root's command instead."""
        root=self.root/'ours';(root/'claude-x').mkdir(parents=True)
        other=self.root/'theirs'/'claude-x';other.mkdir(parents=True)
        (other/'.credentials.json.broker-lock').write_text('')
        instance=self.root/'i'/'instance.json'
        with patch.object(checks,'selected_root',return_value=(root,'named by the instance')):
            self.assertEqual(checks.login_account('claude',root/'claude-x',root,str(instance))[1:],(True,str(instance)))
            account,broker,selector=checks.login_account('claude',other,root,str(instance))
        self.assertEqual((broker,selector),(True,None))
        self.assertIn('--root '+str(other.parent)+' login claude-x',account.login_fix('required'))
        # Review r2 C-b: `--credential-sources` selected root B to check, but the instance's OWN root is A,
        # so `account login --instance` (which acts on A) is never named for B's account.
        with patch.object(checks,'selected_root',return_value=(other.parent,'named by the instance')):
            self.assertEqual(checks.login_account('claude',root/'claude-x',root,str(instance))[2],None)
        # An instance whose root cannot be read names no instance at all.
        with patch.object(checks,'selected_root',side_effect=ValueError('no registry')):
            self.assertEqual(checks.login_account('claude',root/'claude-x',root,str(instance))[2],None)

if __name__=='__main__':unittest.main()
