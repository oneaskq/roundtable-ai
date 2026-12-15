const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const context={window:{}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,"../static/answer-tools.js"),"utf8"),context);
const {occurrences} = context.window.RoundtableAnswerTools;
const found = (text,query)=>JSON.parse(JSON.stringify(occurrences(text,query)));

test("literal answer search never treats punctuation or pasted code as patterns",()=>{
  for (const pattern of ["(.)+","\\d","[abc]","(.*)*","🚴","$&","?/","${}","|？","{x}","<img src=x>"]) {
    const text = "这里有 "+pattern+"。下一行\n"+pattern;
    assert.deepEqual(found(text,pattern),[[4,4+pattern.length],[text.length-pattern.length,text.length]],pattern);
  }
  assert.deepEqual(found("abABab","aB"),[[0,2],[2,4],[4,6]]);
  assert.deepEqual(found("İ1😊里1","1"),[[1,2],[5,6]]);
  assert.deepEqual(found("xxx","xx"),[[0,2]]);
  assert.deepEqual(found("xxx",""),[]);
  assert.deepEqual(found("x".repeat(200),"x".repeat(151)),[]);
});

test("matches preserve exact positions and reconstruct the original message",()=>{
  const text = "中文原文。\n| **代码** | 变量 a[0] | 09:30 |\n\t".repeat(841);
  for (const word of ["原文","09:30","a[0]","*","|"," "]) {
    const matches=found(text,word);
    assert.equal(matches.length,text.split(word).length-1);
    let prev=0;
    for(const [start,end] of matches) {
      assert.equal(text.slice(start,end),word);
      assert.ok(prev<=start);
      prev=end;
    }
  }
});
