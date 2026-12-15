const {test} = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const context = vm.createContext({window:{}});
for (const file of ["delivery-intent","answer-charts"]) {
  vm.runInContext(fs.readFileSync(path.join(__dirname,"../static/"+file+".js"),"utf8"),context);
}
const {breakdown} = context.window.RoundtableCharts;
const rows = values => Object.freeze(values.map((value,i)=>Object.freeze({value,label:"项目"+i})));

test("Auto totals one complete list before sending, while advice and ambiguous units stay on the full path",()=>{
  const {discussionChoice} = context.window.RoundtableDelivery;
  for (const [prompt,summary] of [
    ["看看本月生活开支的构成。房租：1800元，餐饮：1080元，交通：450元，日用品：270元。","4 项合计 3,600 元"],
    ["甲0.1元，乙0.2元，各占多少？","2 项合计 0.3 元"],
    ["背单词30分钟，阅读60分钟，画个饼图","2 项合计 90 分钟"]]) {
    const result=discussionChoice(prompt);
    assert.equal(result.mode,"quick",prompt);
    assert.ok(result.reason.includes(summary),result.reason);
    assert.equal(discussionChoice(prompt,"auto",{materials:true}).mode,"roundtable");
    assert.equal(discussionChoice(prompt,"deep").mode,"deep");
  }
  for (const prompt of ["甲10人，乙20份，画个饼图","甲10人，乙20人，甲15人，算占比","未知，乙20人，甲15人，各占多少",
    "房租1800元，餐饮1200元，各占多少？该怎么调整？","房租1800元，餐饮1200元，各占多少？帮我核实。",
    "套餐甲3元，套餐乙6元，画饼图","甲0人，乙5人，算占比","甲约10人，乙20人，画饼图","周一1人，周二2人，画饼图"]) {
    assert.equal(discussionChoice(prompt).mode,"roundtable",prompt);
  }
});

test("share chart sums original decimal amounts exactly, keeping displayed amounts unmodified",()=>{
  const result = breakdown(rows(["1800","1080","450","270"]),"元");
  assert.equal(result.total,"3600");
  assert.equal(result.largest,0);
  assert.equal(result.rounded,false);
  assert.deepEqual(result.parts.map(p=>p.percent),["50%","30%","12.5%","7.5%"]);
  assert.equal(breakdown(rows(["0.1","0.20","0.3000"]),"元").total,"0.6");
  const uneven = breakdown(rows(["0","0.00001","999999999999.99999"]),"元");
  assert.equal(uneven.total,"1000000000000");
  assert.equal(uneven.largest,2);
  assert.equal(uneven.rounded,true);
  assert.deepEqual(uneven.parts.map(p=>p.percent),["0%","<0.1%",">99.9%"]);
  assert.equal(uneven.parts[2].value,"999999999999.99999");
  assert.equal(breakdown(rows(["33.33","33.33","33.34"]),"%").total,"100");
});

test("shares reject invalid, incomplete percentages, and non-comparable data",()=>{
  for (const invalid of ["",null,undefined,NaN,Infinity,-2,"-0","0.005001","1a","1e2","01","1,000","1000000000000"]) {
    assert.equal(breakdown(rows([invalid,"2","7"]),"元"),null);
  }
  for (const data of [[],[1],[0,0],[0,1,0],Array(8).fill(1)]) assert.equal(breakdown(rows(data),"分钟"),null);
  for (const data of [[30,60],[50,51],["99.9","0.09999"]]) assert.equal(breakdown(rows(data),"%"),null);
  assert.equal(breakdown([{label:"A",value:"1"},{label:" a ",value:"3"}],"元"),null);
  assert.equal(breakdown([{label:"",value:"1"},{label:"钱",value:"3"}],"元"),null);
});

test("drawing values match a minute-by-minute integer check through a full day",()=>{
  for (let total=2; total<=1440; ++total) {
    for (const t of new Set([1,2,3,total-1,total-2,Math.floor(total/3),Math.ceil(total/2),Math.ceil(total/16),Math.floor(total*2/3)])) {
      if (t<=0 || t>=total) continue;
      const p = breakdown(rows([t,total-t]),"分钟");
      assert.ok(Math.abs(p.parts[0].ratio+p.parts[1].ratio-1)<1e-12);
      assert.equal(p.total,String(total));
      // Half up at the first decimal, with no forced 0 or 100 for a positive slice.
      const value = Math.round(1000*t/total);
      assert.equal(p.parts[0].percent,value === 0 ? "<0.1%" : value===1000 ? ">99.9%" : value/10 + "%");
    }
  }
});
