const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const context={window:{}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,"../static/answer-comparison.js"),"utf8"),context);
const {groups} = context.window.RoundtableComparison;

function session(n=3) {
  const messages=[],entries=[];
  for (let i=0;i<n;i++) {
    const answer={id:"a"+i,role:"assistant",content:"回答"+i};
    const question={id:"q"+i,role:"user",content:i?"换个模型试试":"@Kimi 请列出两种方法。"};
    messages.push(question, answer);
    const decision={response_kind:"direct_member",result_message_id:answer.id};
    if (i) decision.question_turns_back=i;
    const item={kind:"assistant",provider:["kimi","qwen","deepseek"][i%3],content:answer.content};
    entries.push({run:{status:"completed",decision,discussion:[item]},answer,item});
  }
  return {messages,entries};
}

test("one comparison belongs to the last verified reply and survives unrelated later turns",()=>{
  for (const n of [2,3,4]) {
    const {messages,entries}=session(n);
    messages.unshift({role:"assistant",content:"已编辑的旧答复",superseded_by:"a0"});
    messages.push({role:"user",content:"另一个问题"});
    const links=groups(messages,entries);
    assert.equal(links.size,1);
    const group=links.get("a"+(n-1));
    assert.equal(group.question,messages[1].content);
    assert.deepEqual(Array.from(group.answers,x=>x.id),entries.map(e=>e.answer.id));
    assert.equal(group.answers[0].item,entries[0].item);
  }
});

test("a stripped scope, gap, changed answer or extra material cannot link to an earlier question",()=>{
  for(const change of [
    ({messages})=>{ messages.splice(1,1); },
    ({messages})=>{ messages[0].superseded_by="other"; },
    ({messages})=>{ messages[2].role="assistant"; },
    ({messages})=>{ messages[2].review_target="review"; },
    ({messages})=>{ messages[1].review_target="review"; },
    ({entries:e})=>{ e[1].run.decision.question_only=true; },
    ({entries:e})=>{ e[2].run.decision.recent_pairs=1; },
    ({entries:e})=>{ e[2].run.decision.question_turns_back=1; },
    ({entries:e})=>{ e[0].run.status="failed"; },
    ({entries:e})=>{ e[1].run.decision.response_kind="quick_group"; },
    ({entries:e})=>{ e[0].run.decision.result_message_id="new"; },
    ({entries:e})=>{ e[0].item.draft_withheld=true; },
    ({entries:e})=>{ e[0].item.later_user_notes=["note"]; },
    ({entries:e})=>{ e[2].item.source_warning="缺少出处"; },
    ({entries:e})=>{ e[0].run.discussion.push({kind:"user"}); },
    ({entries:e})=>{ e[2].run.sources=["source"]; },
    ({entries:e})=>{ e[2].run.delivery_mode="files"; },
    ({entries:e})=>{ e[0].item.content=""; },
  ]) {
    const data=session();
    change(data);
    assert.ok(!groups(data.messages,data.entries).has("a2"),String(change));
  }
  for (const bad of [true,-1,0,4,"1",1.25,undefined]) {
    const {messages,entries}=session(2);
    entries[1].run.decision.question_turns_back=bad;
    assert.equal(groups(messages,entries).size,0,String(bad));
  }
});
