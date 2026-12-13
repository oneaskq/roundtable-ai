const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const context = {window:{}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/decision-journal.js'), 'utf8'),context);
const {reviewFocus, attachAnswers} = context.window.RoundtableJournal;

test('only one visible assistant turn carries a short archived answer, even across user interjections', () => {
  for (const response_kind of ['direct_member','quick_group']) {
    const run = {status:'completed', decision:{response_kind, result_message_id:'result'}};
    const message = {id:'result', role:'assistant'};
    const entries = [{run,item:{kind:'assistant'}},{run,item:{kind:'assistant'}},{run,item:{kind:'user'}}];
    attachAnswers(entries,[message]);
    assert.deepEqual(entries.map(row=>row.answer), [undefined,message,undefined]);
    for (const alt of [{...message,role:'user'}, {...message,superseded_by:'edit'}, {...message,id:'other'}]) {
      assert.equal(attachAnswers([{run,item:{kind:'assistant'}}],[alt])[0].answer, undefined);
    }
  }
});

test('the review preview uses only the user-entered fields, with no implicit submission or hidden metadata', () => {
  const note = {title:'PRIVATE TITLE', id:'PRIVATE ID', choice:'甲', outcome:'顺利', change:'时间调整'};
  const preview = reviewFocus(note);
  assert.match(preview,/甲/);
  assert.match(preview,/顺利/);
  assert.match(preview,/时间调整/);
  assert.doesNotMatch(preview,/PRIVATE/);
  assert.ok(reviewFocus({choice:'选'.repeat(240),outcome:'结'.repeat(300),change:'改'.repeat(300)}).length <= 1000);
  assert.doesNotMatch(reviewFocus({}),/undefined|结果是|我的选择/);
});
