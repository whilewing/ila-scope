"""Scheduler unit tests execute shipped JS; identity tests use actual HTTP parser."""
import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch
from ila_scope.scope_js import SCOPE_JS
from ila_scope.tests.test_scope_profile import scope_fixture

class RefreshLifecycle(unittest.TestCase):
    def run_js(self,body):
        function=SCOPE_JS[SCOPE_JS.index('async function refreshAll('):SCOPE_JS.index('function wireDrag(')]
        prefix="""const assert=require('node:assert/strict');
let cfg={},polling=false,busy=false,frozen=false,refreshPending=false,epoch=0;
const cards=new Map([['one',{}]]),el=()=>({}),api=async()=>({}),evmPump=()=>{};
let calls=0,active=0,maxActive=0,release,started;
const entered=new Promise(r=>started=r),gate=new Promise(r=>release=r);
async function refreshCard(){calls++;active++;maxActive=Math.max(maxActive,active);if(calls===1){started();await gate;}active--;}
"""
        result=subprocess.run(['node','-e',prefix+function+'\n(async()=>{'+body+'})().catch(e=>{console.error(e);process.exitCode=1;});'],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)

    def test_explicit_refresh_during_old_poll_coalesces_without_auto(self):
        self.run_js("""const old=refreshAll();await entered;
// Apply completed while old request was awaiting: request its replacement.
await refreshAll();await refreshAll();release();await old;
assert.equal(calls,2);assert.equal(maxActive,1);assert.equal(polling,false);
""")

    def test_auto_ticks_do_not_queue_unbounded_repaints(self):
        self.run_js("""const old=refreshAll();await entered;
for(let i=0;i<1000;i++)await refreshAll(false);
release();await old;assert.equal(calls,1);assert.equal(maxActive,1);
""")

    def test_freeze_cancels_pending_and_busy_mutation_requests_afterwards(self):
        self.run_js("""const old=refreshAll();await entered;await refreshAll();
frozen=true;release();await old;assert.equal(calls,1);
assert.equal(refreshPending,false);await refreshAll();assert.equal(calls,1);
frozen=false;busy=true;await refreshAll();assert.equal(calls,1);
busy=false;await refreshAll();assert.equal(calls,2);assert.equal(maxActive,1);
""")

class InstanceEndpoint(unittest.TestCase):
    def test_actual_readonly_instance_without_csv_and_legacy_bans(self):
        with scope_fixture(2) as (_,o,http):
            before=o.config();sessions={k:s.supervisor._session_id for k,s in o.multi.sources.items()}
            for c in o.document['channels']:Path(c['csv_path']).unlink(missing_ok=True)
            with patch.object(o,'status',side_effect=AssertionError('identity must not analyze')),patch.object(o.multi,'start',side_effect=AssertionError('must not capture')):
                code,raw,headers=http.call('GET','/api/instance')
                self.assertEqual(code,200,raw)
                payload=json.loads(raw)
                self.assertEqual(payload,dict(app='ILA Scope',version='0.6.2',pid=os.getpid(),host='127.0.0.1',port=12345))
                self.assertEqual(headers['X-ILA-Scope-Pid'],str(os.getpid()))
                self.assertEqual(headers['X-ILA-Scope-Version'],'0.6.2')
                for route in ('/api/config','/api/capture/start','/api/scan','/api/multi/start','/api/instance'):
                    self.assertEqual(http.call('POST',route,{})[0],409,route)
                for route in ('/api/config','/api/capture/start','/api/multi/status'):
                    self.assertEqual(http.call('GET',route)[0],409,route)
            self.assertEqual(o.config(),before)
            self.assertEqual(sessions,{k:s.supervisor._session_id for k,s in o.multi.sources.items()})
