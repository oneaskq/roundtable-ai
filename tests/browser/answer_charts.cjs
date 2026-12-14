const {test}=require("node:test");
const assert=require("node:assert/strict");
const {isolatedPage,launch}=require("./isolated.cjs");
const {fees,schedule,trend}=require("../fixtures/answer_charts.json");

// Re-use the real formatter with simulated metadata from an older conversation.
async function setup(t) {
  const browser=await launch(), errors=[];
  t.after(async()=>{await browser.close();assert.deepEqual(errors,[]);});
  const page=await isolatedPage(browser,errors,true);
  await page.evaluate(examples=>{
    const {schedule,fees,trend}=examples;
    const excerpt=schedule.reply.match(/14:00.*?背口语。/)[0];
    const rows=excerpt.slice(0,-1).split("，").map(slot=>{
      const [start,end]=slot.match(/\d\d:\d\d/g).map(t=>Number(t.slice(0,2))*60+Number(t.slice(3)));
      const label=slot.slice(11);
      return {label,start,end,rest:label==="休息"};
    });
    const series=(item, count, unit) => {
      const lines=item.reply.split("\n").slice(1,count+1);
      return {kind:item.visual,unit,excerpt:lines.join("\n"),rows:lines.map(line=>{
        const [label,amount]=line.split("：");
        return {label,value:amount.slice(0,-unit.length)};
      })};
    };
    window.chartExamples={
      schedule:{kind:"timeline",excerpt,rows}, trend:series(trend,4,"人"), fees:series(fees,3,"元/月"),
    };
    const target=document.createElement("div");
    target.id="sample"; target.className="message-content report-content";
    target.style.padding="16px";
    document.querySelector("#app-shell").hidden=true;
    document.body.append(target);
    window.showSample=(name,changes={})=>{
      const text=examples[name].reply;
      const chart={...window.chartExamples[name],...changes};
      target.replaceChildren(window.RoundtableMessage.render(text,null,false,null,chart,"example"));
    };
  }, {fees,trend,schedule});
  return page;
}

test("small and large charts retain exact data, scale relative widths and support keyboard and touch",async t=>{
  const page=await setup(t);
  for (const width of [320,360,390,768,1280]) {
    await page.setViewportSize({width,height:844});
    await page.evaluate(w=>{document.documentElement.dataset.theme=w%3===0?"light":"dark";},width);
    for(const name of ["schedule","fees","trend"]){
      await page.evaluate(type=>window.showSample(type),name);
      const card=page.locator(".answer-chart");
      assert.equal(await card.count(),1);
      const clipped=await card.evaluate(node=>[node,...node.querySelectorAll("button,.chart-task,.chart-number,.chart-time")]
        .filter(el=>el.scrollWidth>el.clientWidth+1).map(el=>el.className));
      assert.deepEqual(clipped,[],name+" at "+width);
      assert.equal(await page.evaluate(()=>document.body.scrollWidth<=innerWidth),true);
      if(name==="schedule"){
        const widths=await card.locator(".chart-segment").evaluateAll(nodes=>nodes.map(n=>n.getBoundingClientRect().width));
        assert.ok(Math.abs(widths[2]/widths[1]-6)<.08);
        await card.getByRole("button",{name:"任务",exact:true}).press("Space");
        assert.match(await card.innerText(),/90 分钟/);
      } else if(name==="trend"){
        const plot=card.locator(".chart-plot");
        await plot.tap({position:{x:2,y:30}});
        assert.match(await card.locator(".chart-trend-readout").innerText(),/110 人/);
        await card.locator(".chart-value").nth(2).press("Enter");
        assert.match(await card.locator(".chart-trend-readout").innerText(),/141 人/);
      }
      await card.getByRole("button",{name:"原文",exact:true}).tap();
      assert.equal(await card.locator(".chart-original").textContent().then(s=>s.replace(/\s/g,"")),
        await page.evaluate(n=>window.chartExamples[n].excerpt.replace(/\s/g,""),name));
    }
  }
});

test("missing, stale or malformed projections, code and drafts leave the original visible",async t=>{
  const page=await setup(t);
  const checks=await page.evaluate(({schedule,fees})=>{
    const results=[], target=document.querySelector("#sample"), {rows}=window.chartExamples.schedule;
    for(const changes of [
      {rows:null}, {rows:[{...rows[0],label:"<img src=x>"},...rows.slice(1)]}, {rows:[]},
      {kind:"__proto__"},{kind:"bogus"}, {excerpt:"14:01–14:40休息"}, {rows:[{...rows[0],end:99},...rows.slice(1)]},
    ]){
      window.showSample("schedule",changes);
      results.push(!target.querySelector(".answer-chart, img")&&target.textContent===schedule.reply);
    }
    const stale={summary:{recommendation:"陈旧的结论"},answer_chart:window.chartExamples.schedule};
    target.replaceChildren(window.RoundtableMessage.render(schedule.reply,stale));
    results.push(!target.querySelector(".answer-chart")&&target.textContent===schedule.reply);
    target.replaceChildren(window.RoundtableMessage.render(fees.reply,null,false,"只发这段",window.chartExamples.fees));
    results.push(!target.querySelector(".answer-chart")&&target.textContent.includes("只发这段"));
    target.replaceChildren(window.RoundtableMessage.literalJSON(JSON.stringify({answer:schedule.reply})));
    results.push(!target.querySelector(".answer-chart")&&!!target.querySelector("code"));
    return results;
  },{schedule,fees});
  assert.ok(checks.every(Boolean));
});

test("a comparison matches the complete saved report, fits narrow screens and yields to short text",async t=>{
  const page=await setup(t);
  await page.evaluate(()=>{
    const options=[{name:"A",tradeoffs:"快但贵。",conditions:"确认最终价格。"},
      {name:"B",tradeoffs:"便宜但慢。"}];
    const recommendation="偏好速度时选 A，否则选 B。";
    const text="## 当前建议与条件\n"+recommendation+"\n\n## 方案比较\n以下比较由模型整理，需结合主要依据和未决事项判断。\n"+
      "- A：快但贵；适用条件或未知项：确认最终价格。\n- B：便宜但慢。\n\n## 核查\n价格待确认。";
    window.compareSample=(change={},saved=text)=>{
      const data={result_message_id:"msg",summary:{options,recommendation},option_comparison:{expanded:false},...change};
      document.querySelector("#sample").replaceChildren(window.RoundtableMessage.render(saved,data,false,null));
    };
    window.compareSample();
    window.savedText=text;
  });
  const card=page.locator(".answer-comparison");
  assert.equal(await card.evaluate(el=>el.open),false);
  await card.locator("summary").press("Enter");
  assert.equal(await card.evaluate(el=>el.open),true);
  for(const width of [320,390,768,1280]){
    await page.setViewportSize({width,height:720});
    assert.equal(await card.evaluate(el=>el.scrollWidth<=el.clientWidth),true);
    assert.match(await card.innerText(),/确认最终价格/);
    assert.match(await card.innerText(),/报告未说明/);
    assert.equal(await card.locator(".comparison-label").first().isVisible(),width<500);
  }
  await page.evaluate(()=>window.compareSample({},window.savedText.replace("便宜但慢","已修改")));
  assert.equal(await card.count(),0);
  assert.match(await page.locator(".report-details").textContent(),/已修改/);
  await page.evaluate(()=>window.compareSample({},window.savedText.replace("## 核查","- C：备选。\n## 核查")));
  assert.equal(await card.count(),0);
  await page.evaluate(()=>window.compareSample({short_delivery:true}));
  assert.equal(await card.count(),0);
});
