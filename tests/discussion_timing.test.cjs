const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const window = {};
vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../static/discussion-timing.js'), 'utf8'), {window});
test('progress reads slow down in background and offline, resume immediately and keep foreground backoff', () => {
  const {pollDelay} = window.RoundtableTiming;
  assert.equal(pollDelay({quick:true}),450);
  assert.equal(pollDelay({quick:false}),1000);
  assert.equal(pollDelay({quick:true,failures:2}),1350);
  assert.equal(pollDelay({failures:50}),10000);
  assert.equal(pollDelay({failures:50,immediate:true}),0);
  assert.equal(pollDelay({online:false,immediate:true}),10000);
  for (const quick of [false,true]) {
    const interval = pollDelay({quick,hidden:true,immediate:true});
    assert.equal(Math.floor(60000 / interval),4);
    assert.equal(pollDelay({quick,hidden:true,online:false}),interval);
  }
});
test('a hidden tab stops updating the elapsed label and reads the clock again when shown', () => {
  let tick, now = 0;
  const start = '2026-01-01T12:00:00Z';
  const context = {window:{},Date:{parse:Date.parse,now:()=>Date.parse(start)+now},
    setInterval:fn=>{tick=fn;},clearInterval:()=>{tick=null;}};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../static/discussion-timing.js'), 'utf8'),context);
  const element = {isConnected:true,closest:()=>null,ownerDocument:{hidden:false}};
  const run = {workflow:'decision_v1',status:'running',created_at:start};
  const monitor = () => context.window.RoundtableTiming.monitor(element,run);
  monitor();
  assert.equal(typeof tick,'function');
  element.ownerDocument.hidden=true;
  monitor();
  assert.equal(tick,null);
  now=20000;
  element.ownerDocument.hidden=false;
  monitor();
  assert.equal(element.textContent,'已用 20 秒');
});
test('a brief queue does not flash a timer, longer waits and subsecond outcomes stay accurate', () => {
  let tick, now = 0;
  const start = '2026-01-01T12:00:00Z';
  const context = {window:{},Date:{parse:Date.parse,now:()=>Date.parse(start)+now},
    setInterval:fn=>{tick=fn;},clearInterval:()=>{tick=null;}};
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../static/discussion-timing.js'), 'utf8'),context);
  const {metrics,monitor} = context.window.RoundtableTiming;
  const element = {isConnected:true,closest:()=>null};
  const run = {workflow:'decision_v1',status:'queued',created_at:start,decision:{response_kind:'direct_member'}};
  monitor(element,run);
  assert.equal(element.textContent,'');
  now=4999; tick();
  assert.equal(element.textContent,'');
  now=5000; tick();
  assert.equal(element.textContent,'已用 5 秒');
  run.status='completed';
  run.finished_at='2026-01-01T12:00:00.250Z';
  monitor(element,run);
  assert.equal(tick,null);
  assert.equal(element.textContent,'');
  assert.deepEqual(Array.from(metrics(run)),['整轮回复 不到 1 秒']);
});
test('timings skip questions, subtract the confirmed pause, and survive a reload', () => {
  const run = {workflow:'decision_v1', status:'completed', created_at:'2026-01-01T12:00:00Z',
    finished_at:'2026-01-01T12:01:16Z', decision:{clarification_wait_ms:35000}, discussion:[
      {kind:'assistant',role:'clarifier',content:'问题',created_at:'2026-01-01T12:00:03Z'},
      {kind:'assistant',role:'analysis_p1',content:'建议',created_at:'2026-01-01T12:00:46Z'}]};
  assert.deepEqual(Array.from(window.RoundtableTiming.metrics(run)), ['首条判断 11 秒','最终报告 41 秒']);
  run.status = 'paused'; run.discussion = []; assert.equal(window.RoundtableTiming.metrics(run).length, 0);
});

test('resuming a failed round excludes the pause without moving its first published judgement', () => {
  const run = {workflow:'decision_v1', status:'completed', created_at:'2026-01-01T12:00:00Z',
    finished_at:'2026-01-01T14:00:35Z', decision:{resume_waits:[
      ['2026-01-01T12:00:15Z', '2026-01-01T13:00:15Z'],
      ['2026-01-01T13:00:19Z', '2026-01-01T14:00:19Z'], ['broken'], null,
    ]}, discussion:[{kind:'assistant', role:'analysis_p1', content:'初步建议', created_at:'2026-01-01T12:00:09Z'}]};
  assert.deepEqual(Array.from(window.RoundtableTiming.metrics(run)), ['首条判断 9 秒', '最终报告 35 秒']);
  run.discussion[0].created_at = '2026-01-01T13:00:18Z';
  assert.deepEqual(Array.from(window.RoundtableTiming.metrics(run)), ['首条判断 18 秒', '最终报告 35 秒']);
});
