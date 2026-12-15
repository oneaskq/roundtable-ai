const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const context = {window:{}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,"../static/answer-charts.js"),"utf8"),context);
const {trialSchedule,scheduleHint} = context.window.RoundtableCharts;

function agenda(tasks, gaps=[]) {
  const rows=[];
  let t=0;
  function add(label,length,rest) {
    rows.push(Object.freeze({label,start:t,end:t+length,rest}));
    t+=length;
  }
  tasks.forEach(([label,length],i)=>{
    if(i && gaps[i-1]) add("休息",gaps[i-1],true);
    add(label,length,false);
  });
  return Object.freeze(rows);
}
const tasks=[["背单词",30],["复习语法",60],["背单词",30],["复习马原",30],["背单词",30],["背口语",30]];
const original=agenda(tasks,[10,10,10,10,10]);

test("share hints agree with both schedule denominators, and refer only to the previous direct pair",()=>{
  vm.runInNewContext(fs.readFileSync(path.join(__dirname,"../static/delivery-intent.js"),"utf8"),context);
  const {queries,skip} = require("./fixtures/schedule_shares.json");
  const run = (id,chart) => ({status:"completed",decision:{result_message_id:id,response_kind:"direct_member"},
    discussion:[{kind:"assistant",answer_chart:chart}]});
  const table=run("table",{kind:"timeline",rows:original});
  for (const [question,label,minutes,active,elapsed] of queries) {
    const hint=scheduleHint(question,table,"table");
    assert.ok(hint.includes(label+" "+minutes+" 分钟"),question);
    assert.equal(hint.includes("任务 210 分钟的 "+active),!!active,question);
    assert.equal(hint.includes("全程 260 分钟的 "+elapsed),!!elapsed,question);
  }
  for (const question of skip) assert.equal(scheduleHint(question,table,"table"),"",question);
  const prior = run("last");
  const messages = [
    {role:"user",content:"帮我安排日程"},{role:"assistant",content:"14:00…",id:"table"},
    {role:"user",content:queries[0][0]},{role:"assistant",content:"约占 30%",id:"last"}];
  const testHint = (messages,runs=[table,prior])=>scheduleHint("那算上休息呢？",prior,"last",()=>({messages,runs}));
  assert.equal(testHint(messages),"按上张时间表，背单词 90 分钟，占全程 260 分钟的 34.6%。");
  assert.equal(testHint(messages.slice(2)),"");
  assert.equal(testHint(messages,[prior]),"");
  for(const [index,extra] of [[0,{review_target:true}],[1,{id:"earlier"}],[2,{quoted_answer:"上一份"}],
    [2,{content:"实际花了多少时间？"}],[3,{content:"新日程 15:00 开始，休息 20%"}],[3,{superseded_by:"new"}]]) {
    assert.equal(testHint(messages.map((m,i)=>i===index ? {...m,...extra}:m)),"");
  }
});

test("a lookup uses only the latest complete visible answer, including repeated tasks",()=>{
  const {lookups} = require("./fixtures/answer_charts.json").schedule;
  const rows = trialSchedule(original,14*60,10).rows;
  const answer = {kind:"assistant",answer_chart:{kind:"timeline",rows}};
  const run = {status:"completed",decision:{result_message_id:"last",response_kind:"direct_member"},discussion:[answer]};
  const expected = {end:"18:20 结束",breaks:"休息 5 次，共 50 分钟",task_minutes:"任务共 210 分钟，不含休息",
    elapsed_minutes:"全程 260 分钟，休息 50 分钟",named_task:"背单词共 90 分钟"};
  for(const [kind,questions] of Object.entries(lookups)) for(const question of questions) {
    assert.equal(scheduleHint(question,run,"last"),kind==="skip" ? "" : "按上张时间表，"+expected[kind]+"。",question);
  }
  const question=lookups.end[0];
  assert.equal(scheduleHint(question,run,"other"),"");
  for (const extra of [{status:"failed"},{discussion:[]},{discussion:[answer,answer]},
    {discussion:[{...answer,schedule_warning:"请核对"}]},
    {discussion:[{kind:"assistant",answer_chart:{kind:"timeline",rows:rows.slice(1)}}]},
    {discussion:[{kind:"assistant",answer_chart:{kind:"timeline",rows:[...rows.slice(2),rows[0]]}}]}]) {
    assert.equal(scheduleHint(question,{...run,...extra},"last"),"");
  }
});

test("try another start and break length without merging or changing any task",()=>{
  for (const rows of [original,agenda(tasks)]) {
    for (let gap=0;gap<=60;gap++) for (let start=0;start<1440;start+=15) {
      const end=start+210+5*gap;
      const trial=trialSchedule(rows,start,gap);
      if(end>1440){
        assert.equal(trial.overflow,end-1440);
        assert.equal(trial.rows,undefined);
        continue;
      }
      assert.equal(trial.rows[0].start,start);
      assert.equal(trial.end,end);
      assert.equal(trial.rows.at(-1).end,end);
      assert.equal(trial.rows.length,gap ? 11 : 6);
      const placed=[];
      trial.rows.forEach(({label,start,end,rest},i)=>{
        if(i) assert.equal(start,trial.rows[i-1].end);
        if(rest) assert.equal(end-start,gap);
        else placed.push([label,end-start]);
      });
      assert.deepEqual(placed,tasks);
    }
  }
});

test("a non-uniform agenda can only move as a whole",()=>{
  for(const gaps of [[5,10,5,10,5],[10,0,10,10,10],[90,90,90,90,90]]) {
    const rows=agenda(tasks,gaps);
    assert.equal(trialSchedule(rows,60,10),null);
    const trial=trialSchedule(rows,60,null);
    assert.equal(trial.rows.length,rows.length);
    trial.rows.forEach((row,i)=>{
      assert.equal(row.label,rows[i].label);
      assert.equal(row.start,rows[i].start+60);
      assert.equal(row.end,rows[i].end+60);
    });
  }
});

test("reject malformed data, invalid times and overlapping slots",()=>{
  for (const bad of [undefined,-1,1.5,NaN,Infinity,"5",1440]) {
    assert.equal(trialSchedule(original,bad,10),null);
    assert.equal(trialSchedule(original,0,bad),null);
  }
  assert.equal(trialSchedule(original,0,61),null);
  for (const invalid of [null,[],original.slice(0,2),[null,...original],[...original,...original]]) {
    assert.equal(trialSchedule(invalid,0,5),null);
  }
  assert.equal(trialSchedule(original,14*60,10).end,18*60+20);
  assert.equal(trialSchedule(original,14*60,5).end,17*60+55);
  assert.equal(trialSchedule(original,14*60+30,5).end,18*60+25);
});
