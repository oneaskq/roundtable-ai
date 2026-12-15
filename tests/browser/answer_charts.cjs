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

test("opening the full chart preserves the inline view, reading position and selected data",async t=>{
  const page=await setup(t);
  await page.setViewportSize({width:320,height:650});
  await page.evaluate(()=>{
    Object.defineProperty(navigator,"clipboard",{value:{writeText:async value=>{window.copied=value;}}});
    const scroll=document.querySelector("#sample");
    scroll.style.cssText="padding:16px; height:500px; overflow:auto";
    window.showSample("schedule");
    scroll.scrollTop=28;
  });
  const by=selector=>page.locator(selector);
  const expand=by(".answer-chart > .chart-heading .chart-zoom");
  const dialog=by("dialog.chart-viewer[open]");
  const scroll=()=>by("#sample").evaluate(el=>el.scrollTop);
  const top=await scroll();
  assert.ok(top>0);
  await expand.tap();
  await dialog.waitFor();
  assert.equal(await dialog.locator(".chart-slot").count(),11);
  assert.equal(await dialog.evaluate(d=>d.contains(document.activeElement)),true);
  assert.ok(await dialog.evaluate(d=>{
    const r=d.querySelector(".chart-slot:last-child").getBoundingClientRect();
    return d.scrollWidth<=d.clientWidth+1 && r.bottom<=innerHeight && r.right<=innerWidth;
  }));
  await dialog.getByRole("button",{name:"任务",exact:true}).tap();
  await dialog.getByRole("button",{name:"复制任务统计"}).tap();
  assert.match(await page.evaluate(()=>window.copied),/背单词\t90\t3/);
  await dialog.getByRole("button",{name:"原文",exact:true}).tap();
  assert.ok((await dialog.locator(".chart-original").textContent()).includes("18:20"));
  await dialog.getByRole("button",{name:"关闭大图"}).tap();
  await by("dialog.chart-viewer").waitFor({state:"detached"});
  assert.equal(await scroll(),top);
  assert.ok(await expand.evaluate(b=>document.activeElement===b));
  assert.equal(await by(".answer-chart").getAttribute("data-view"),"slots");
  await page.setViewportSize({width:1024,height:768});
  await page.evaluate(()=>window.showSample("trend"));
  await by(".chart-value").first().press("Enter");
  await expand.press("Enter");
  assert.match(await dialog.locator(".chart-trend-readout").innerText(),/110 人/);
  await dialog.locator(".chart-value").nth(2).press("Enter");
  assert.match(await dialog.locator(".chart-trend-readout").innerText(),/141 人/);
  await page.keyboard.press("Escape");
  await by("dialog.chart-viewer").waitFor({state:"detached"});
  assert.match(await by(".chart-trend-readout").innerText(),/110 人/);
  await page.evaluate(()=>window.showSample("fees"));
  await expand.click();
  assert.equal(await dialog.locator(".chart-bar").count(),3);
  await page.mouse.click(6,6);
  await by("dialog.chart-viewer").waitFor({state:"detached"});
  await expand.click();
  await page.evaluate(()=>window.showSample("schedule"));
  assert.equal(await by("dialog.chart-viewer").count(),0);
  await by(".chart-switch button[data-view=tasks]").click();
  await expand.press("Enter");
  assert.equal(await dialog.getAttribute("data-view"),"tasks");
  await page.setViewportSize({width:844,height:360});
  await dialog.locator("button[data-view=slots]").click();
  const region=dialog.getByRole("region",{name:"时间安排内容"});
  await region.focus();
  await page.keyboard.press("End");
  await page.waitForFunction(()=>{
    const scroll=document.querySelector(".chart-viewer .chart-body");
    return scroll && scroll.scrollTop>0 && scroll.scrollHeight-scroll.clientHeight-scroll.scrollTop<2;
  });
  const close=dialog.getByRole("button",{name:"关闭大图"});
  assert.ok(await close.evaluate(b=>b.getBoundingClientRect().top>=0 && b.getBoundingClientRect().bottom<innerHeight));
  await close.click();
  await by("dialog.chart-viewer").waitFor({state:"detached"});
});

test("trial schedules change locally, preserve all tasks and never replace the original text or copy",async t=>{
  const page=await setup(t);
  await page.setViewportSize({width:390,height:844});
  const by=s=>page.locator(s);
  await page.evaluate(()=>{
    Object.defineProperty(navigator,"clipboard",{value:{writeText:async value=>{window.copied=value;}}});
    window.showSample("schedule");
  });
  const panel=by("dialog.schedule-trial[open]");
  const start=panel.locator(".trial-start"), gap=panel.locator(".trial-pause"), status=panel.locator(".trial-status");
  const action=by(".answer-chart > .chart-body .schedule-try");
  const original=await by(".answer-chart > .chart-body").textContent();
  await action.tap();
  assert.equal(await panel.locator(".chart-slot").count(),11);
  assert.equal(await start.inputValue(),"14:00");
  assert.equal(await gap.inputValue(),"10");
  assert.ok(await panel.locator(".trial-reset").isDisabled());
  await panel.getByRole("button",{name:"每次休息减少5分钟"}).tap();
  assert.match(await status.innerText(),/17:55 结束，比原计划提前 25 分钟/);
  await panel.getByRole("button",{name:"推迟15分钟"}).press("Enter");
  await panel.getByRole("button",{name:"推迟15分钟"}).press("Space");
  assert.match(await status.innerText(),/18:25 结束，比原计划推迟 5 分钟/);
  await panel.getByRole("button",{name:"复制试排结果"}).click();
  const rows=(await page.evaluate(()=>window.copied)).split("\n");
  assert.equal(rows.length,12);
  assert.equal(rows[1],"14:30\t15:00\t背单词\t30");
  assert.equal(rows[2],"15:00\t15:05\t休息\t5");
  assert.equal(rows.at(-1),"17:55\t18:25\t背口语\t30");
  await gap.fill("0");
  assert.equal(await panel.locator(".chart-slot").count(),6);
  assert.match(await status.innerText(),/18:00 结束/);
  await gap.fill("61");
  assert.ok(await panel.locator(".trial-copy-action").isHidden());
  assert.equal(await gap.getAttribute("aria-invalid"),"true");
  await gap.fill("5");
  await start.fill("23:30");
  assert.match(await status.innerText(),/超出当天 205 分钟.*20:05/);
  assert.ok(await panel.locator(".trial-copy-action").isHidden());
  assert.match(await panel.locator(".trial-fallback").innerText(),/原安排/);
  await start.fill("20:05");
  assert.match(await status.innerText(),/24:00 结束/);
  await panel.locator(".trial-reset").click();
  assert.equal(await start.inputValue(),"14:00");
  assert.equal(await gap.inputValue(),"10");
  for (const [width,height] of [[320,568],[390,844],[667,352],[1280,820]]) {
    await page.setViewportSize({width,height});
    assert.ok(await panel.evaluate(p=>[p,...p.querySelectorAll(".chart-body,button,.chart-slot,.trial-stepper")].every(
      n=>n.scrollWidth<=n.clientWidth+1)));
    assert.ok(await panel.locator(".trial-copy-action").evaluate(n=>{
      const r=n.getBoundingClientRect();
      return r.bottom<=innerHeight && n.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2));
    }));
  }
  await page.keyboard.press("Escape");
  await panel.waitFor({state:"detached"});
  assert.ok(await action.evaluate(n=>n===document.activeElement));
  assert.equal(await by(".answer-chart > .chart-body").textContent(),original);
  await by(".chart-copy").click();
  assert.match(await page.evaluate(()=>window.copied),/17:50\t18:20\t背口语\t30$/);
  await by(".chart-switch button[data-view=tasks]").click();
  await by(".chart-zoom").click();
  await by(".chart-viewer .schedule-try").click();
  await gap.fill("3");
  await panel.getByRole("button",{name:"关闭试排"}).click();
  await panel.waitFor({state:"detached"});
  assert.equal(await by(".chart-viewer[open]").getAttribute("data-view"),"tasks");
  await page.keyboard.press("Escape");
  await by(".chart-viewer").waitFor({state:"detached"});
  await by(".chart-switch button[data-view=text]").click();
  assert.equal(await by(".schedule-try").count(),0);
});

test("copying a chart keeps cells, units and durations, with a safe failure state",async t=>{
  const page=await setup(t);
  await page.setViewportSize({width:320,height:640});
  await page.evaluate(()=>{
    Object.defineProperty(navigator,"clipboard",{value:{writeText:async value=>{window.copied=value;}}});
    window.showSample("schedule");
  });
  const copied=async name=>{
    await page.getByRole("button",{name,exact:true}).click();
    return page.evaluate(()=>window.copied);
  };
  const slots=(await copied("复制时间表")).split("\n");
  assert.equal(slots.length,12);
  assert.equal(slots[0],"开始\t结束\t任务\t分钟");
  assert.equal(slots.at(-1),"17:50\t18:20\t背口语\t30");
  await page.getByRole("button",{name:"任务",exact:true}).click();
  assert.equal(await copied("复制任务统计"),
    "任务\t分钟\t段数\n背单词\t90\t3\n复习语法\t60\t1\n复习马原\t30\t1\n背口语\t30\t1\n休息\t50\t5");
  await page.getByRole("button",{name:"原文",exact:true}).click();
  assert.equal(await page.locator(".chart-copy").count(),0);
  await page.evaluate(()=>window.showSample("trend"));
  assert.equal(await copied("复制数据表"),"时间\t人\n1月\t110\n2月\t134\n3月\t141\n4月\t183");
  await page.evaluate(()=>{
    const rows=[{label:"=1+1",value:"4"},{label:"\u200B@note\tother",value:"6"}];
    const excerpt=rows.map(row=>row.label+" "+row.value+" 元").join("\n");
    document.querySelector("#sample").replaceChildren(window.RoundtableMessage.render(
      excerpt,null,false,null,{kind:"bars",excerpt,unit:"元",rows}));
  });
  assert.equal(await copied("复制数据表"),"项目\t元\n'=1+1\t4\n'\u200B@note other\t6");
  await page.evaluate(()=>{navigator.clipboard.writeText=async()=>{throw Error("blocked");};window.showSample("fees");});
  await page.getByRole("button",{name:"复制数据表"}).click();
  await page.getByText("复制失败，请选中文本").waitFor();
  assert.equal(await page.evaluate(()=>document.body.scrollWidth<=innerWidth),true);
});

test("wide tables open row by row, keep positions and copy the same cells in either view",async t=>{
  const page=await setup(t);
  await page.setViewportSize({width:320,height:660});
  const answer = ["| 项目 | 周次 | 负责人 | 地点 | 费用 | 备注 |", "|---|---|---|---|---:|---|",
    "| **晨读** | 1 | 小林 | [图书馆](https://example.com/) | 18 | =1+1 |",
    "| 复盘 | 2 | 小雨 | 北门 | 12 | |",
    ...Array.from({length:22},(_,i)=>"| 复习 | "+(i+3)+" | 小陈 | 教室一 | 20 | 周末 |")].join("\n");
  await page.evaluate(answer=>{
    document.documentElement.dataset.theme="dark";
    Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.copied=text;}}});
    document.querySelector("#sample").replaceChildren(window.RoundtableMessage.render(answer));
    document.querySelector(".message-table-wrap").scrollLeft=45;
  },answer);
  const active=page.locator("dialog.table-viewer[open]");
  const reader=active.locator(".table-reader");
  const original=page.locator(".message-table-wrap");
  const expand=page.getByRole("button",{name:"放大表格"});
  const button=name=>active.getByRole("button",{name,exact:true});
  const position=locator=>locator.evaluate(b=>[b.scrollLeft,b.scrollTop]);
  const start=await position(original);
  assert.ok(start[0]>0);
  await expand.tap();
  await active.waitFor();
  assert.equal(await active.getAttribute("aria-label"),"查看表格，24 行 · 6 列");
  assert.equal(await button("逐行").getAttribute("aria-pressed"),"true");
  assert.equal(await reader.locator(".table-fields").count(),24);
  assert.deepEqual(await reader.locator(".table-fields").first().locator("dt").allTextContents(),
    ["项目","周次","负责人","地点","费用","备注"]);
  assert.equal(await reader.locator("strong").first().innerText(),"晨读");
  assert.equal(await reader.locator("a").first().getAttribute("href"),"https://example.com/");
  assert.equal(await reader.locator(".table-empty").innerText(),"空白");
  assert.equal(await reader.evaluate(b=>b.scrollWidth<=b.clientWidth+1),true);
  await reader.evaluate(b=>{b.scrollTop=325;});
  await button("复制表格").tap();
  const copied=await page.evaluate(()=>window.copied);
  assert.equal(copied.split("\n").length,25);
  assert.equal(copied.split("\n")[1],"晨读\t1\t小林\t图书馆\t18\t'=1+1");
  assert.equal(copied.split("\n")[2],"复盘\t2\t小雨\t北门\t12\t");
  await button("表格").tap();
  await active.locator(".pin-heading.pin-first").waitFor();
  await reader.evaluate(b=>b.scrollTo(154,246));
  const saved=await position(reader);
  assert.ok(saved[0]>0&&saved[1]>0);
  assert.ok(await reader.evaluate(b=>{
    const first=b.querySelector("th").getBoundingClientRect(), rect=b.getBoundingClientRect();
    return Math.abs(first.left-rect.left)<=1 && Math.abs(first.top-rect.top)<=1;
  }));
  await button("逐行").tap();
  assert.deepEqual(await position(reader),[0,325]);
  await button("表格").tap();
  assert.deepEqual(await position(reader),saved);
  await button("关闭表格").tap();
  await page.locator("dialog.table-viewer").waitFor({state:"detached"});
  assert.deepEqual(await position(original),start);
  assert.equal(await expand.evaluate(b=>document.activeElement===b),true);
  await page.setViewportSize({width:1280,height:820});
  await expand.press("Enter");
  assert.equal(await button("表格").getAttribute("aria-pressed"),"true");
  await button("复制表格").click();
  assert.equal(await page.evaluate(()=>window.copied),copied);
  await page.keyboard.press("Escape");
  await page.locator("dialog.table-viewer").waitFor({state:"detached"});
  await expand.click();
  await page.evaluate(()=>window.showSample("fees"));
  assert.equal(await page.locator("dialog.table-viewer").count(),0);
});

test("inline tables pin short labels, and repeated header citations open the right original",async t=>{
  const page=await setup(t);
  await page.setViewportSize({width:320,height:660});
  await page.evaluate(()=>{
    const sample = document.querySelector("#sample");
    const message = window.RoundtableMessage;
    sample.replaceChildren(message.render([
      "| 地点 | 开放时间 [S1] | 环境 | 费用 | 备注 |", "|---|---|---|---|---|",
      "| 校图书馆 | 08:00–22:00 | 安静 | 免费 [S2] | 北门 |",
      "| 社区书房 | 09:00–21:30 | 较安静 | 15 元 [S3] | 南门 |"
    ].join("\n")));
    sample.append(message.directSources({id:"demo",source_quotes:["S1","S2","S3"].map((source,i)=>
      ({source,line:i+1,excerpt:"第 "+i+" 个来源",name:"资料 "+source}))},sample));
  });
  const inline=page.locator(".message-table-wrap");
  await page.locator(".message-table-wrap.pin-first.more-columns").waitFor();
  const first=inline.locator("td").first();
  const x=await first.evaluate(n=>n.getBoundingClientRect().x);
  await inline.evaluate(n=>n.scrollLeft=n.scrollWidth);
  await page.locator(".message-table-wrap:not(.more-columns)").waitFor();
  assert.ok(await inline.evaluate(n=>n.scrollLeft>0));
  assert.ok(Math.abs(await first.evaluate(n=>n.getBoundingClientRect().x)-x)<=1);
  assert.equal(await inline.locator("td").nth(1).evaluate(n=>getComputedStyle(n).whiteSpace),"nowrap");
  const dialog=page.locator(".table-viewer[open]");
  for (const [mode,source] of [["逐行","S3"],["表格","S2"],["逐行","S1"]]) {
    await page.getByRole("button",{name:"放大表格"}).click();
    await dialog.getByRole("button",{name:mode,exact:true}).click();
    await dialog.getByRole("button",{name:"查看原文 "+source}).last().click();
    await dialog.waitFor({state:"detached"});
    const evidence=page.locator(".direct-source[open]");
    await evidence.waitFor();
    assert.match(await evidence.locator("summary").innerText(),new RegExp("原文 "+source));
    assert.equal(await evidence.locator("summary").evaluate(n=>n===document.activeElement),true);
    await evidence.locator("summary").click();
  }
  await page.setViewportSize({width:1260,height:860});
  await page.locator(".message-table-wrap:not(.pin-first)[tabindex='-1']").waitFor();
});

test("an empty table has no row view, and a very long first heading never covers the data",async t=>{
  const page=await setup(t);
  await page.setViewportSize({width:320,height:640});
  await page.evaluate(()=>{
    document.querySelector("#sample").replaceChildren(window.RoundtableMessage.render(
      "| 带有较长说明的第一列表头 | 金额 | 项目 | 备注 | 来源 |\n|---|---|---|---|---|"));
  });
  await page.locator(".message-table-wrap.more-columns").waitFor();
  assert.equal(await page.locator(".message-table-wrap.pin-first").count(),0);
  await page.getByRole("button",{name:"放大表格"}).tap();
  const dialog=page.locator(".table-viewer[open]");
  assert.equal(await dialog.getAttribute("aria-label"),"查看表格，0 行 · 5 列");
  assert.equal(await dialog.getByRole("button",{name:"逐行"}).count(),0);
  assert.equal(await dialog.locator("th").count(),5);
  await page.keyboard.press("Escape");
});

test("extra cells stay visible with the original table and cannot be copied as a truncated grid",async t=>{
  const page=await setup(t);
  const answer="| 项目 | 金额 |\n|---|---|\n| 学费 | 60 | <img src=no> 40 元 |\n| 住宿 | 80 |";
  await page.evaluate(text=>{
    Object.defineProperty(navigator,"clipboard",{value:{writeText:async s=>{window.result=s;}}});
    document.querySelector("#sample").replaceChildren(window.RoundtableMessage.render(text));
  },answer);
  assert.match(await page.locator(".table-mismatch pre").innerText(), /第 1 行原文\n.*<img src=no> 40 元/);
  assert.equal(await page.locator("#sample img, #sample .table-zoom").count(),0);
  await page.getByRole("button",{name:"复制表格原文",exact:true}).tap();
  assert.equal(await page.evaluate(()=>window.result),answer);
});

test("wide Markdown tables copy as a safe grid and soft wrap leaves code byte for byte intact", async t => {
  const page = await setup(t);
  await page.setViewportSize({width:320,height:720});
  const code = 'const subject = "' + '保留原始文本'.repeat(18) + '";\n  run(subject);';
  const answer = [
    "| **时间** | 任务 | 备注 | 成本 | 状态 |", "|---|---|---|---:|---|",
    "| 14:00 | **复习** | [读书笔记](https://example.com/) | 18 | `=1+1` |",
    "| 14:30 | 研讨\\|问答 | 早\t到 | 12 | +3 |",
    "| 15:00 | 简单复盘 |", "", "```javascript", code, "```"
  ].join("\n");
  await page.evaluate(answer => {
    Object.defineProperty(navigator, "clipboard", {value:{writeText:async text=>{window.copied = text;}}});
    document.querySelector("#sample").replaceChildren(window.RoundtableMessage.render(answer));
  }, answer);
  const wider = selector => page.locator(selector).evaluate(el => el.scrollWidth > el.clientWidth + 1);
  assert.ok(await wider(".message-table-wrap"));
  assert.equal(await wider("body"),false);
  await page.getByRole("button",{name:"复制表格"}).click();
  assert.equal(await page.evaluate(()=>window.copied),
    "时间\t任务\t备注\t成本\t状态\n14:00\t复习\t读书笔记\t18\t'=1+1\n14:30\t研讨|问答\t早 到\t12\t'+3\n15:00\t简单复盘\t\t\t");
  const toggle = page.getByRole("button",{name:"自动换行"});
  assert.ok(await wider("#sample pre"));
  await toggle.tap();
  assert.equal(await wider("#sample pre"),false);
  await page.getByRole("button",{name:"复制代码"}).tap();
  assert.equal(await page.evaluate(()=>window.copied),code);
  assert.equal(await page.locator("#sample pre code").textContent(),code);
  await toggle.tap();
  assert.ok(await wider("#sample pre"));
  await page.evaluate(text => document.querySelector("#sample").replaceChildren(
    window.RoundtableMessage.literalJSON(JSON.stringify({text}))),code);
  assert.equal(await toggle.getAttribute("aria-pressed"),"true");
  assert.equal(await wider("#sample pre"),false);
  assert.equal(await wider("body"),false);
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
