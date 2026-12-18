const {test} = require("node:test");
const assert = require("node:assert/strict");
const {members, origin, isolatedPage, launch} = require("./isolated.cjs");

test("memory search reaches an unrendered note, exposes the exact passage and keeps conflicting edits open",async t=>{
  const browser = await launch(), errors = [];
  t.after(async () => { await browser.close(); assert.deepEqual(errors,[]); });
  const text = "读书计划\n" + "学完做个记录。".repeat(460) + "🌱周末读书会";
  const memories = Array.from({length:30}, (_,i) => ({id:"m"+i, content:i===28 ? text : "学习安排 "+i,
    source:"manual", updated_at:"2026-03-02T08:30:00Z"}));
  const responses = new Map([["/api/memories",{enabled:true,memories}]]);
  const page = await isolatedPage(browser,errors,true,members,{responses});
  await page.locator("#menu-toggle").click();
  await page.locator(".account-settings summary").click();
  await page.locator("button[data-view=memories]").click();
  const rows = page.locator(".memory-list li"), more = page.locator(".memory-more");
  const search = page.getByRole("searchbox",{name:"搜索记忆"});
  await more.waitFor();
  assert.equal(await rows.count(),24);
  await search.fill("周末读书会");
  assert.equal(await rows.count(),1);
  assert.ok(await more.isHidden());
  const hit = rows.locator("mark");
  const pos = await hit.boundingBox();
  assert.ok(pos && pos.y > 0 && pos.y + pos.height <= 844,JSON.stringify(pos));
  assert.equal(await hit.innerText(),"周末读书会");
  assert.match(await rows.innerText(),/🌱周末读书会/);
  await rows.getByRole("button",{name:"展开全文"}).click();
  assert.equal(await rows.locator(".memory-text").textContent(),text);
  await rows.getByRole("button",{name:"收起"}).click();
  await search.fill("");
  await more.click();
  assert.equal(await rows.count(),30);
  assert.ok(await more.isHidden());
  await search.fill("周末读书会");
  let attempted;
  await page.route(origin+"/api/memories/m28",route=>{
    attempted=route.request().postDataJSON();
    memories[28] = {...memories[28], content:"周末读书会已改到下午", updated_at:"2026-03-03T08:30:00Z"};
    return route.fulfill({status:409,json:{error:"这条记忆已更新。请保留你的修改，关闭后重新核对。"}});
  });
  await rows.getByRole("button",{name:"修改记忆"}).click();
  const field = page.locator("#dialog-fields [name=content]");
  await field.fill("我在手机上编辑的内容");
  await page.locator("#dialog-submit").click();
  await page.locator("#dialog-error").waitFor();
  assert.equal(attempted.previous_updated_at,"2026-03-02T08:30:00Z");
  assert.equal(await field.inputValue(),"我在手机上编辑的内容");
  await page.locator("#dialog-close").click();
  assert.equal(await rows.locator(".memory-text").textContent(),"周末读书会已改到下午");
});

test("the two scope switches stay aligned and preserve independent memory choices", async t => {
  const browser = await launch(), errors = [];
  t.after(async () => {await browser.close(); assert.deepEqual(errors,[]);});
  const page = await isolatedPage(browser,errors,true);
  await page.setViewportSize({width:320,height:650});
  await page.locator("#composer-options > summary").tap();
  const scope = page.getByRole("switch",{name:"仅用本次对话和所选资料"});
  const memory = page.getByRole("switch",{name:"暂停个人记忆"});
  for (const control of [scope,memory]) {
    const fits = await control.evaluate(input => {
      const text = input.parentElement.querySelector("span").getBoundingClientRect();
      const toggle = input.getBoundingClientRect();
      return text.right <= toggle.left && toggle.right <= innerWidth && toggle.bottom <= innerHeight &&
        Math.abs((text.top+text.bottom)-(toggle.top+toggle.bottom)) < 4;
    });
    assert.ok(fits);
  }
  await scope.tap();
  assert.ok(await memory.isDisabled());
  assert.ok(await memory.isChecked());
  await scope.tap();
  assert.equal(await memory.isChecked(),false);
  await memory.tap();
  await scope.tap();
  await scope.tap();
  assert.equal(await memory.isChecked(),true);
  assert.equal(await memory.isEnabled(),true);
  assert.equal(await scope.isChecked(),false);
  await page.keyboard.press("Escape");
  await page.locator("#message-input").fill("比较两个方案");
  await page.locator("#send-message").tap();
  assert.match(await page.locator("#consent-privacy").innerText(), /自动检索.*暂停读取和学习/);
});

test("a review survives model setup in this view only, never submitting or saving pasted text", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  for (const count of [0, 1]) {
    const responses = new Map([["/api/model-settings", {mode:"server", server_available:false,
      server_members:[], personal_ready_count:0, providers:[], connections:[]}]]);
    const page = await isolatedPage(browser, errors, true, members.slice(0, count), {responses});
    const writes = [];
    page.on("request", req => { if (req.method() !== "GET") writes.push(req.url()); });
    const modal = page.locator("#review-dialog"), original = page.locator("#review-original");
    const text = "第一份报价包含运费，第二份不含。";
    await page.locator("#review-starter").tap();
    assert.match(await modal.innerText(), count ? /还需接入一个模型/ : /至少两个可用模型/);
    assert.equal(await page.locator("#review-start").isVisible(), false);
    await original.fill(text);
    await page.locator("#review-focus").fill("请核对运费");
    await page.locator("#review-configure").tap();
    const back = page.locator(".review-return");
    await back.waitFor();
    assert.doesNotMatch(await page.locator("#models-view").innerText(), /默认模型可直接使用/);
    assert.equal(await page.evaluate(needle =>
      JSON.stringify([sessionStorage, localStorage]).includes(needle), text), false);
    responses.set("/api/capabilities", {team:{revision:"new", members, default_member_ids:["a", "b"],
      configured:true, decision_ready:true, quick_ready:true}});
    await back.tap();
    await modal.waitFor();
    assert.equal(await original.inputValue(), text);
    assert.equal(await page.locator("#review-focus").inputValue(), "请核对运费");
    assert.equal(await page.locator("#review-members :checked").count(), 2);
    assert.ok(await page.locator("#review-start").isEnabled());
    await page.locator("#review-cancel").tap();
    await page.locator("#review-starter").tap();
    assert.equal(await original.inputValue(), "");
    assert.deepEqual(writes, []);
    await page.close();
  }
  assert.deepEqual(errors, []);
});

test("the product example compares identical traffic mixes before and after login without sending anything", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  for (const guest of [true, false]) {
    const page = await isolatedPage(browser, errors, guest, members, {guest});
    const writes = [];
    page.on("request", req => { if (req.method() !== "GET") writes.push(req.url()); });
    if (guest) await page.locator("#guest-expand").click();
    const show = guest ? page.getByRole("button",{name:"产品决策示例"}) : page.locator(".home-intro button");
    const modal = page.locator("#discussion-example");
    await show.click();
    assert.equal(await modal.isVisible(), true);
    assert.match(await modal.innerText(), /不调用模型/);
    assert.equal(await modal.locator("#example-use").isVisible(), !guest);
    const next = modal.locator(".demo-next");
    const share = modal.locator("#demo-share");
    for (const [key, heading] of [["overview","多出的 800 人"], ["channels","两个渠道"], ["decision","暂缓全面上线"]]) {
      if(key!=="overview") await next.click();
      assert.ok(await modal.locator('[value="' + key + '"]').isChecked());
      assert.match(await modal.locator("section:visible h3").innerText(), new RegExp(heading));
    }
    await share.press("Home");
    for(let value=0;value<=100;value+=5){
      if(value)await share.press("ArrowRight");
      assert.equal(await share.inputValue(),String(value));
      const old=value*20+(100-value)*5, current=value*19+(100-value)*4;
      const actual=await modal.locator("[data-count]").allTextContents();
      assert.deepEqual(actual.map(s=>Number(s.replace(/,/g,""))),[old,current]);
      assert.deepEqual(await modal.locator("[data-rate]").allTextContents(),[old/100+"%",current/100+"%"]);
      assert.equal(old-current,100);
    }
    await next.click();
    assert.ok(await modal.locator('[value="overview"]').isChecked());
    await page.keyboard.press("Escape");
    assert.equal(await modal.isVisible(), false);
    assert.equal(await show.evaluate(n => n === document.activeElement), true);
    await page.setViewportSize({width: 320, height: 568});
    await page.addStyleTag({content: "#discussion-example *{font-size:18px!important}"});
    await show.click();
    assert.equal(await modal.locator('[value="overview"]').isChecked(), true);
    assert.equal(await share.inputValue(),"80");
    assert.ok(await modal.evaluate(n => n.scrollWidth <= n.clientWidth + 1));
    assert.deepEqual(writes, []);
    if (guest) {
      await modal.locator("#example-return").click();
      await page.locator("#guest-collapse").click();
      assert.ok(await page.locator("#guest-question").isVisible());
    } else {
      await modal.locator('[value="decision"]').check();
      await share.press("ArrowLeft");
      await modal.locator("#example-use").click();
      const input = page.locator("#message-input");
      const draft = await input.inputValue();
      assert.match(draft, /占比都调整为 75%/);
      assert.match(draft, /付费率为 19%/);
      assert.doesNotMatch(draft, /暂缓全面上线/);
      assert.equal(await page.locator("#ai-consent").isVisible(), false);
      await show.click();
      assert.equal(await modal.locator("#example-use").isVisible(), false);
      await page.keyboard.press("Escape");
      assert.equal(await input.inputValue(),draft);
    }
    await page.close();
  }
  assert.deepEqual(errors, []);
});

test("Auto suggests the new levels in the actual composer without a provider request", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, true);
  for (const [text, expected] of [
    ["给朋友写一句生日祝福", "Low · DeepSeek"], ["请把“怎样找出产品的盲点？”翻译成英文", "Low · DeepSeek"],
    ["翻译“请输出一个 PDF 文件”", "Low · DeepSeek"], ["分析哪家报价更合适", "High"],
    ["找出三个模型可能共有的盲点", "Max"],
  ]) {
    await page.locator("#message-input").fill(text);
    await page.locator("#send-message").tap();
    assert.equal(await page.locator("#consent-audience").innerText(), expected);
    assert.equal(await page.locator("#discussion-mode").innerText(), "Auto");
    assert.equal(await page.locator("#consent-title").innerText(), "Auto 推荐");
    assert.ok(await page.locator("#consent-history").isHidden());
    assert.equal(await page.locator("#consent-models li").count(), expected.startsWith("Low") ? 1 : 3);
    const budget = page.locator("#consent-limit");
    assert.ok(await budget.isVisible());
    assert.match(await budget.innerText(), expected.startsWith("Low") ? /^调用 1 次$/ : /^最多调用 \d+ 次$/);
    assert.match(await page.locator("#consent-targets").textContent(), /DeepSeek · deepseek-flash/);
    if (expected.startsWith("Low")) {
      assert.equal(await page.locator("#consent-models li").innerText(), "型号 deepseek-flash");
      assert.doesNotMatch(await page.locator("#consent-targets").textContent(), /Kimi|千问/);
    }
    assert.match(await page.locator("#consent-privacy").innerText(), expected.startsWith("Low") ? /不联网检索/ : /自动检索/);
    assert.ok(await page.locator("#ai-consent").evaluate(n => n.scrollWidth <= n.clientWidth + 1));
    await page.locator("#ai-consent-cancel").tap();
    assert.equal(await page.locator("#message-input").inputValue(), text);
  }
  assert.deepEqual(errors, []);
});


test("a saved Low answer opens its real citation on mobile without turning quoted markup or code into controls", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const created_at = "2026-01-02T12:00:00Z", after = "2026-01-02T12:00:03Z";
  const conversation = {id:"chat1", title:"核对场地报价", created_at, updated_at:after};
  const quote = {source:"S1",name:"会议室报价单.txt",line:3,prefix:"费用说明\n",excerpt:"工作日每小时 120 元，周末另计。",suffix:"\n预订后不可退款。"};
  const item = {id:"turn1",kind:"assistant",role:"quick_p1",provider:"kimi",model:"kimi-k3.1-pro",created_at:after,order:1,status:"completed",content:"工作日的价格是每小时 120 元，周末另计。[S1]",source_quotes:[quote]};
  const run={id:"r1",workflow:"decision_v1",decision:{response_kind:"direct_member",direct_provider:"kimi",discussion_mode:"quick",result_message_id:"a1",participants:[{id:"p1",provider:"kimi",label:"Kimi"}]},status:"completed",delivery_mode:"text",steps:[{role:"quick_p1",status:"completed",output:"{}",label:"回答",provider:"kimi",model:"kimi-k3.1-pro"}],discussion:[item],created_at,finished_at:after,max_calls:1,calls_used:1};
  const chat={conversation,messages:[{role:"user",id:"q1",content:"上次收到的报价单里，工作日多少钱？",created_at},{role:"assistant",id:"a1",content:item.content,created_at:after}],tasks:[{id:"t1",goal:"核对价格",status:"completed",runs:[run],events:[],artifacts:[]}]};
  const responses=new Map([["/api/conversations",{conversations:[conversation]}],["/api/conversations/chat1",chat],["/api/conversations/chat1/sources",{sources:[]}]]);
  item.content += "\n\n另见 \x60[S1]\x60 和 [S9]。";
  item.source_warning = "部分引文未能逐字匹配，请先核对原文。";
  quote.suffix += "\n<img src=no> [S1]";
  const page = await isolatedPage(browser, errors, false, members, {responses});
  await page.getByText(conversation.title, {exact:true}).first().click();
  await page.locator(".direct-source").waitFor();
  await page.setViewportSize({width:360,height:760});
  const ref = page.getByRole("button", {name:"查看原文 S1", exact:true});
  assert.equal(await page.locator(".direct-reference").count(), 1);
  assert.equal(await page.locator("#messages code").textContent(), "[S1]");
  assert.equal(await page.locator(".direct-source").evaluate(e => e.open), false);
  await ref.focus();
  await ref.press("Enter");
  const detail = page.locator(".direct-source");
  assert.equal(await detail.evaluate(e => e.open && document.activeElement === e.querySelector("summary")), true);
  assert.equal(await ref.getAttribute("aria-controls"), await detail.getAttribute("id"));
  assert.equal(await detail.locator("mark").textContent(), quote.excerpt);
  assert.equal(await detail.locator("blockquote").textContent(), quote.prefix + quote.excerpt + quote.suffix);
  assert.equal(await detail.locator("img, a, button").count(), 0);
  assert.equal(await detail.evaluate(e => e.getBoundingClientRect().right <= innerWidth), true);
  const check = page.getByRole("button", {name:"补查出处"});
  await page.locator("#message-input").fill("先留着草稿");
  await check.click();
  assert.equal(await page.locator("#message-input").inputValue(), "先留着草稿");
  await page.locator("#message-input").fill("");
  await check.click();
  assert.match(await page.locator("#message-input").inputValue(), /^@Kimi .*标明出处.*原文/);
  assert.equal(await page.locator("#ai-consent").isVisible(), false);
  await page.locator("#message-input").fill("比较两个新方案。");
  await page.locator("#send-message").click();
  const current = page.locator("#consent-current");
  assert.ok(await current.isVisible());
  assert.equal(await current.isChecked(), false);
  await current.check();
  assert.match(await page.locator("#consent-scope").innerText(), /不带历史/);
  assert.match(await page.locator("#consent-privacy").innerText(), /不联网检索。暂停/);
  await page.locator("#ai-consent-cancel").click();
  await page.locator("#send-message").click();
  assert.equal(await current.isChecked(), true);
  assert.ok(await page.locator("#ai-consent-confirm").isVisible());
  await page.locator("#ai-consent-cancel").click();
  await page.locator("#message-input").fill("比较三个新方案。");
  await page.locator("#send-message").click();
  assert.equal(await current.isChecked(), false);
  await page.locator("#ai-consent-cancel").click();
  await page.locator("#message-input").fill("比较两个新方案。");
  await page.locator("#messages .review-action").first().click();
  await page.locator("#review-current").check();
  assert.match(await page.locator("#review-scope").innerText(), /不带历史/);
  assert.doesNotMatch(await page.locator("#review-scope").innerText(), /相关内容/);
  await page.locator("#review-cancel").click();
  assert.equal(await page.locator("#message-input").inputValue(), "比较两个新方案。");
  assert.deepEqual(errors, []);
});

test("small screens show actual saved steps and keep progress labels in the viewport", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, true);
  const render = status => page.evaluate(status => {
    const steps = ["analysis_p1","analysis_p2","review_p1","review_p2","response_p1","response_p2","synthesizer"]
      .map((role, i) => ({role,status:i < 3 ? "completed" : i === 3 ? "running" : "pending"}));
    document.querySelector("#chat-empty").hidden = true;
    document.querySelector("#team-progress").hidden = false;
    window.RoundtableDiscussion.renderStages(document.querySelector("#discussion-stages"), {
      status,workflow:"decision_v1",decision:{phase:"review",discussion_mode:"deep"},steps});
  }, status);
  await render("running");
  const active = page.locator("#discussion-stages [aria-current=step]");
  assert.equal(await active.getAttribute("aria-label"), "交叉核验，进行中，已完成 1/2");
  for (const width of [320, 360, 390, 430]) {
    await page.setViewportSize({width,height:760});
    assert.ok(await active.evaluate(e => e.clientHeight < 32 && e.scrollWidth <= e.clientWidth + 1), String(width));
  }
  await render("completed");
  assert.ok(await page.locator("#discussion-stages").isHidden());
  assert.deepEqual(errors, []);
});

test("report prompts quote only the current recommendation, preserve drafts and wait for explicit consent", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const created_at = "2026-01-02T12:00:00Z";
  const conversation = {id:"chat1", title:"选择会议室", created_at, updated_at:created_at};
  const recommendation = "建议选乙厅。甲只有 12 个座位，乙可以让 14 人全部同场。";
  const run = {id:"r1",workflow:"decision_v1",status:"completed",delivery_mode:"text",created_at,steps:[],discussion:[],
    decision:{discussion_mode:"roundtable",result_message_id:"a1",summary:{recommendation,conditions:["预算 200 元。"]}}};
  const messages = [{role:"user",id:"q1",content:"请比较场地。",created_at},
    {role:"assistant",id:"a1",content:"## 当前建议与条件\n" + recommendation + "\n\n成立条件：\n- 预算 200 元。",created_at}];
  const chat = {conversation,messages,tasks:[{id:"t1",status:"completed",runs:[run],events:[],artifacts:[]}]};
  const responses = new Map([["/api/conversations",{conversations:[conversation]}],["/api/conversations/chat1",chat],
    ["/api/conversations/chat1/sources",{sources:[]}]]);
  const page = await isolatedPage(browser, errors, false, members, {responses});
  const submissions = [];
  page.on("request", req => { if (req.method() === "POST" && !req.url().includes("/drafts")) submissions.push(req.url()); });
  await page.getByText(conversation.title, {exact:true}).first().click();
  await page.locator(".report-questions").waitFor();
  await page.setViewportSize({width:390,height:844});
  const input = page.locator("#message-input");
  for (const [label, expected] of [["解释依据","Low · DeepSeek"],["什么会改变结论","High"],["查找盲点","Max"]]) {
    await page.getByRole("button",{name:label, exact:true}).click();
    const value = await input.inputValue();
    assert.ok(value.startsWith("引用第 1 份圆桌报告：\n> " + recommendation + "\n\n"));
    assert.equal(value.split("引用第").length, 2);
    assert.ok(!value.includes("预算 200 元"));
    await page.locator("#send-message").click();
    assert.equal(await page.locator("#consent-audience").innerText(), expected);
    await page.locator("#ai-consent-cancel").click();
    assert.equal(await input.inputValue(), value);
  }
  await input.fill("我的补充是两人需要提前走。");
  await page.getByRole("button",{name:"解释依据", exact:true}).click();
  assert.match(await input.inputValue(), /我的补充是两人需要提前走。\n这条建议的依据是什么？$/);
  await page.getByRole("button",{name:"查找盲点", exact:true}).click();
  assert.match(await input.inputValue(), /我的补充是两人需要提前走。\n这条建议可能遗漏/);
  assert.doesNotMatch(await input.inputValue(), /依据是什么/);
  await input.fill(await input.inputValue() + "保留我改过的内容。");
  await page.getByRole("button",{name:"解释依据", exact:true}).click();
  assert.match(await input.inputValue(), /保留我改过的内容。\n这条建议的依据是什么？$/);
  assert.equal(await page.locator(".report-questions").evaluate(e => e.scrollWidth <= e.clientWidth + 1), true);
  assert.deepEqual(submissions, []);
  assert.deepEqual(errors, []);
});

test("review counts code points without clipping and lets people swap the fourth model", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const page = await isolatedPage(browser, errors, true, [...members, {id:"d",provider:"kimi",model:"kimi-new",ready:true}]);
  await page.locator("#review-starter").tap();
  const original = page.locator("#review-original"), focus = page.locator("#review-focus");
  const start = page.locator("#review-start"), note = page.locator("#review-length-note");
  const boxes = page.locator("#review-members input");
  assert.ok(await boxes.nth(3).isDisabled());
  assert.match(await page.locator("#review-model-note").innerText(), /先取消一个再换/);
  await boxes.first().uncheck();
  assert.ok(await boxes.nth(3).isEnabled());
  await boxes.nth(3).check();
  assert.ok(await boxes.first().isDisabled());
  const long = "很".repeat(11999) + "😃";
  await original.fill(long + "尾");
  assert.equal(await original.inputValue(), long + "尾");
  assert.equal(await page.locator("#review-original-count").innerText(), "12,001 / 12,000");
  assert.match(await note.innerText(), /原文超出 1 字/);
  assert.ok(await start.isDisabled());
  await original.fill(long);
  assert.ok(await start.isEnabled());
  await focus.fill("证".repeat(1000) + "据");
  assert.match(await note.innerText(), /审查重点超出 1 字/);
  assert.ok(await start.isDisabled());
  await focus.fill("证".repeat(999) + "据");
  assert.ok(await note.isHidden());
  await boxes.nth(1).uncheck();
  await boxes.nth(2).uncheck();
  assert.match(await page.locator("#review-model-note").innerText(), /至少选择 2 个/);
  assert.ok(await start.isDisabled());
  await boxes.nth(1).check();
  assert.ok(await start.isEnabled());
  await page.locator("#review-close").tap();
  await page.locator("#review-starter").tap();
  assert.equal(await original.inputValue(), "");
  assert.equal(await focus.inputValue(), "");
  assert.deepEqual(errors, []);
});

test("review text stays editable when the hourly budget is exhausted and is never sent on reset", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const clock = new Date(), resets_at = new Date(clock.getTime() + 3600000).toISOString();
  const page = await isolatedPage(browser, errors, true, members, {clock, capabilities:{hourly_budget:{remaining:0, resets_at}}});
  await page.locator("#review-starter").tap();
  await page.locator("#review-original").fill("这段文字先留在这里。");
  assert.match(await page.locator("#review-availability").innerText(), /用完/);
  assert.ok(await page.locator("#review-start").isDisabled());
  await page.clock.fastForward(3600100);
  assert.ok(await page.locator("#review-start").isEnabled());
  assert.ok(await page.locator("#review-availability").isHidden());
  assert.equal(await page.locator("#review-original").inputValue(), "这段文字先留在这里。");
  await page.close();
  assert.deepEqual(errors, []);
});

test("ordinary typing leaves model controls intact and still responds to draft and mode changes", async t => {
  const browser = await launch(), errors = [];
  t.after(async () => {await browser.close(); assert.deepEqual(errors, []);});
  const page = await isolatedPage(browser, errors, true);
  const input = page.locator("#message-input"), send = page.locator("#send-message");
  const mode = page.locator("#discussion-mode"), count = page.locator("#composer-count");
  await input.fill("这周有哪些计划");
  await page.evaluate(() => {
    window.pickerEdits = 0;
    const watcher = new MutationObserver(entries => { window.pickerEdits += entries.length; });
    for (const id of ["team-picker", "discussion-mode"]) {
      watcher.observe(document.getElementById(id), {subtree:true, attributes:true, childList:true, characterData:true});
    }
  });
  await input.press("?");
  await input.fill("周二下午图书馆读书。\n".repeat(80));
  await input.press("End");
  await input.press("a");
  assert.ok(await input.evaluate(n => n.scrollHeight > n.clientHeight && n.form.classList.contains("is-multiline")));
  assert.equal(await page.evaluate(() => window.pickerEdits), 0);
  await input.fill("书".repeat(10800));
  assert.equal(await count.innerText(), "10,800 / 12,000");
  await input.fill("导出 CSV 文件");
  assert.ok(await count.isHidden());
  assert.ok(await mode.isHidden());
  await input.fill("问候语");
  assert.ok(await mode.isVisible());
  assert.ok(await input.evaluate(n => !n.form.classList.contains("is-multiline") && n.scrollHeight <= n.clientHeight + 1));
  assert.ok(await send.isEnabled());
  await input.fill("   ");
  assert.ok(await send.isDisabled());
  await input.fill("");
  assert.ok(await page.locator("#starter-prompts").isVisible());
  await input.fill("总结上面的观点");
  await input.press("Enter");
  await page.locator("#ai-consent").waitFor();
  await page.locator("#ai-consent-cancel").tap();
  await input.fill("把上面的观点改成一句话");
  assert.ok(await send.isEnabled());
  assert.ok(await page.locator("#ai-consent").isHidden());
});

test("over-limit drafts survive reload without a partial save, Enter or a clipped emoji", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [], posts = [];
  const page = await isolatedPage(browser, errors, true);
  page.on("request", req => { if (req.method() === "POST") posts.push(req.postDataJSON()); });
  const input = page.locator("#message-input"), submit = page.locator("#send-message");
  const full = "材料".repeat(5999) + "🔎尾", over = full + "字";
  await input.fill(over);
  assert.equal(await input.inputValue(), over);
  assert.equal(await page.locator("#composer-count").innerText(), "12,001 / 12,000");
  assert.match(await page.locator("#composer-length-note").innerText(), /超出 1 字/);
  assert.ok(await submit.isDisabled());
  await input.press("Enter");
  assert.ok(await page.locator("#ai-consent").isHidden());
  await page.reload();
  await page.waitForFunction(() => document.querySelector("#message-input")?.value.endsWith("尾字"));
  assert.equal(await input.inputValue(), over);
  assert.ok(await submit.isDisabled());
  assert.deepEqual(posts, []);
  const saved = page.waitForRequest(req => req.method() === "POST" && req.url().endsWith("/drafts"));
  await input.fill(full);
  assert.equal((await saved).postDataJSON().content, full);
  assert.ok(await submit.isEnabled());
  assert.ok(await page.locator("#composer-length-note").isHidden());
  assert.equal(await page.locator("#composer-count").innerText(), "12,000 / 12,000");
  await input.fill("短问题");
  assert.ok(await page.locator("#composer-count").isHidden());
  assert.deepEqual(errors, []);
});

test("review passages highlight only the selected answer, including emoji, without executing pasted markup", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const created_at="2026-01-02T12:00:00Z", after="2026-01-02T12:00:03Z";
  const conversation={id:"chat1", title:"核对原回答", created_at, updated_at:after};
  const quote="连续订六个月只需 500 元，随时可以免费取消。<b>原文</b>";
  const pre="🔍 旧答复\n" + "月租 100 元，需核实实际条款。\n".repeat(12);
  const original=pre+quote+"\n建议直接确认预订。<img src=no>";
  const start=Array.from(pre).length;
  const item={id:"turn1",kind:"assistant",role:"analysis_p1",provider:"kimi",model:"kimi-k3.1-pro",created_at:after,order:1,status:"completed",content:"先别直接预订。按每月 100 元算，六个月是 600 元。差额 100 元和免费取消条款都需要向商家核实。",review_passage:{question_id:"q1",start,end:start+Array.from(quote).length}};
  const run={id:"r1",workflow:"decision_v1",decision:{phase:"analysis",discussion_mode:"deep",answer_review:{question_id:"q1"},participants:[{id:"p1",provider:"kimi",label:"Kimi"},{id:"p2",provider:"deepseek",label:"DeepSeek"}]},status:"completed",delivery_mode:"text",steps:[{role:"analysis_p1",status:"completed",label:"独立分析",provider:"kimi",model:"kimi-k3.1-pro"}],discussion:[item, {...item,id:"turn2",order:2,role:"analysis_p2",provider:"deepseek",content:"请核对优惠说明。",review_passage:{unmatched:true}}],created_at,finished_at:after,max_calls:14,calls_used:1};
  const chat={conversation,messages:[{role:"user",id:"q1",content:"请独立审查这个回答。",review_target:{kind:"pasted",text:original},created_at}],tasks:[{id:"t1",goal:"请独立审查这个回答。",status:"completed",runs:[run],events:[],artifacts:[]}]};
  const responses=new Map([["/api/conversations",{conversations:[conversation]}],["/api/conversations/chat1",chat],["/api/conversations/chat1/sources",{sources:[]}]]);

  const page=await isolatedPage(browser,errors,false,members,{responses});
  await page.getByText(conversation.title,{exact:true}).first().click();
  await page.setViewportSize({width:360,height:760});
  const detail = page.locator(".review-passage");
  await detail.locator("summary").click();
  assert.match(await detail.locator("summary").innerText(), /第 14 行/);
  assert.equal(await detail.locator("mark").textContent(), quote);
  assert.notEqual(await detail.locator("blockquote").textContent(), original);
  assert.match(await page.locator(".direct-source-warning").innerText(), /未能准确定位/);
  const toggle = detail.locator("button");
  await toggle.click();
  assert.equal(await detail.locator("blockquote").textContent(), original);
  assert.equal(await detail.locator("img, b").count(), 0);
  assert.ok(await detail.locator("mark").evaluate(mark => {
    const box = mark.parentElement.getBoundingClientRect(), selected = mark.getBoundingClientRect();
    return selected.top >= box.top && selected.bottom <= box.bottom + 1;
  }));
  await toggle.click();
  assert.ok((await detail.locator("blockquote").textContent()).startsWith("…"));
  assert.equal(await detail.evaluate(el => el.scrollWidth <= el.clientWidth + 1), true);
  assert.deepEqual(errors, []);
});

test("recovery keeps saved steps compact, reviews immutable participants and never retries on its own", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors=[], posts=[];
  const created_at="2026-01-02T12:00:00Z", after="2026-01-02T12:00:03Z";
  const conversation={id:"chat1", title:"审查会议室方案", created_at, updated_at:after};
  const participants=members.map((m,i)=>({...m,id:"p"+(i+1),label:["DeepSeek","Kimi","千问"][i]}));
  const saved=["独立分析 · DeepSeek","独立分析 · Kimi","独立分析 · 千问","交叉核验 · Kimi","交叉核验 · 千问"];
  const recovery={stage:"review_p1",label:"交叉核验 · DeepSeek",remaining:8,needed:4,budget:{remaining:12},saved,revision:after};
  const run={id:"r1",workflow:"decision_v1",decision:{phase:"review",discussion_mode:"deep",answer_review:{question_id:"q1"},participants,recovery},status:"failed",error:"交叉核验 · DeepSeek 的回复不完整或格式有误，本轮未标记完成。",delivery_mode:"text",steps:[],discussion:[],created_at,finished_at:after,max_calls:14,calls_used:6};
  const chat={conversation,messages:[{role:"user",id:"q1",content:"请独立审查这个回答。\n重点看预算是否足够。",review_target:{kind:"pasted",text:"方案甲报价最低，直接预订即可。"},created_at}],tasks:[{id:"t1",goal:"请独立审查这个回答。\n重点看预算是否足够。",status:"failed",runs:[run],events:[],artifacts:[]}]};
  const responses=new Map([["/api/conversations",{conversations:[conversation]}],["/api/conversations/chat1",chat],["/api/conversations/chat1/sources",{sources:[]}]]);
  for (const limit of ["ready","hour","round"]) {
    recovery.remaining = limit === "round" ? 3 : 8;
    recovery.budget.remaining = limit === "hour" ? 1 : 12;
    const page=await isolatedPage(browser,errors,false,members.slice(0,1),{responses});
    page.on("request",r => { if (r.method() !== "GET") posts.push(r.url()); });
    await page.getByText(conversation.title,{exact:true}).first().click();
    await page.setViewportSize({width:320,height:720});
    const card = page.locator("#resume-card"), start = page.locator("#request-reply");
    await card.waitFor();
    assert.match(await card.innerText(), /已保存的 5 步/);
    assert.match(await card.innerText(), /至少需 4 次调用/);
    assert.equal(await page.locator("#resume-steps").isVisible(), false);
    assert.equal(await start.isDisabled(), limit !== "ready");
    if (limit === "ready") {
      await page.locator("#resume-count").click();
      assert.deepEqual(await page.locator("#resume-steps li").allTextContents(), saved);
      await start.click();
      const dialog=page.locator("#form-dialog");
      assert.match(await dialog.innerText(), /DeepSeek · Kimi · 千问/);
      assert.match(await dialog.innerText(), /暂停个人记忆/);
      assert.match(await dialog.innerText(), /可能计费/);
      assert.ok(await dialog.evaluate(node => node.scrollWidth <= node.clientWidth + 1));
      await page.locator("#dialog-cancel").click();
      assert.ok(await card.isVisible());
    } else {
      assert.match(await page.locator("#resume-blocked").innerText(),limit === "hour" ? /小时额度不足/ : /本轮次数不足/);
    }
    assert.ok(await card.evaluate(node => node.scrollWidth <= node.clientWidth + 1));
    await page.close();
  }
  assert.deepEqual(posts, []);
  assert.deepEqual(errors, []);
});

test("format feedback preserves drafts, addresses only the original member and copies literal JSON", async t => {
  const browser = await launch();
  t.after(() => browser.close());
  const errors = [];
  const created_at = "2026-01-02T12:00:00Z", after = "2026-01-02T12:00:03Z";
  const conversation = {id:"fmt1",title:"活动文案",created_at,updated_at:after};
  const item = {id:"r01",kind:"assistant",role:"quick_p1",provider:"kimi",model:"kimi-k3.1-pro",
    created_at:after,order:1,status:"completed",content:"1. 走出教室\n2. 认识新朋友",
    output_format:{issues:["要求 3 条，回复中有 2 个列表项。"],request:"列出 3 条，每条单独一行。"}};
  const run = {id:"r1",workflow:"decision_v1",decision:{response_kind:"direct_member",direct_provider:"kimi",
    discussion_mode:"quick",result_message_id:"a1",participants:[{id:"p1",provider:"kimi",label:"Kimi"}]},
    status:"completed",delivery_mode:"text",steps:[{role:"quick_p1",status:"completed",output:"{}",label:"回答",
      provider:"kimi",model:item.model}],discussion:[item],created_at,finished_at:after,max_calls:1,calls_used:1};
  const chat = {conversation,messages:[{role:"user",id:"q1",content:"写三条宣传语",created_at},
    {role:"assistant",id:"a1",content:item.content,created_at:after}],
    tasks:[{id:"t1",goal:"写三条宣传语",status:"completed",runs:[run],events:[],artifacts:[]}]};
  const responses = new Map([["/api/conversations",{conversations:[conversation]}],["/api/conversations/fmt1",chat],
    ["/api/conversations/fmt1/sources",{sources:[]}]]);
  const page = await isolatedPage(browser,errors,false,members,{responses});
  await page.getByText(conversation.title,{exact:true}).first().click();
  await page.locator(".format-feedback").waitFor();
  await page.setViewportSize({width:360,height:740});
  const input = page.locator("#message-input");
  const button = page.getByRole("button",{name:"填入修改要求"});
  await input.fill("先别覆盖我写的内容");
  await button.click();
  assert.equal(await input.inputValue(),"先别覆盖我写的内容");
  await input.fill("");
  await button.click();
  assert.match(await input.inputValue(), /^@Kimi .*列出 3 条/);
  assert.equal(await page.locator("#ai-consent").isVisible(),false);
  assert.ok(await button.evaluate(e => e.getBoundingClientRect().right <= innerWidth));
  await page.locator("#send-message").click();
  await page.locator("#consent-audience").waitFor();
  assert.equal(await page.locator("#consent-audience").innerText(),"Low · Kimi");
  assert.equal(await page.locator("#consent-models li").count(),1);
  await page.locator("#ai-consent-cancel").click();
  await page.close();

  item.output_format = {type:"json"};
  item.content = '{"name":"**原文**","markup":"<img src=x>","fee":0.1234567890123456789012345}';
  chat.messages[1].content = item.content;
  const json = await isolatedPage(browser,errors,false,members,{responses});
  await json.getByText(conversation.title,{exact:true}).first().click();
  const code = json.locator(".team-chat-bubble pre code");
  await code.waitFor();
  await json.setViewportSize({width:360,height:740});
  assert.equal(await code.innerText(),item.content);
  assert.equal(await code.locator("strong, img, a").count(),0);
  await json.evaluate(() => Object.defineProperty(navigator,"clipboard",
    {value:{writeText:async text => { window.copied = text; }}}));
  await json.getByRole("button",{name:"复制 JSON",exact:true}).click();
  assert.equal(await json.evaluate(() => window.copied),item.content);
  assert.equal(await json.evaluate(() => document.body.scrollWidth <= innerWidth),true);
  assert.deepEqual(errors,[]);
});

test("study walkthrough recalculates five gaps locally and fills only an empty composer on demand",async t=>{
  const browser=await launch(),errors=[];
  t.after(async()=>{await browser.close();assert.deepEqual(errors,[]);});
  for(const guest of [true,false]){
    const page=await isolatedPage(browser,errors,true,members,{guest});
    const writes=[];
    page.on("request",req=>{if(req.method()!=="GET")writes.push(req.url());});
    if (guest) await page.locator("#guest-expand").click();
    const open=guest ? page.getByRole("button",{name:"产品决策示例"}) : page.locator(".home-intro button");
    await open.click();
    const modal=page.locator("#discussion-example");
    const study=modal.locator("#example-study");
    await modal.getByRole("button",{name:"学习日程"}).click();
    assert.equal(await study.isVisible(),true);
    assert.equal(await study.locator(".chart-slot").count(),11);
    assert.match(await study.locator("#example-finish").textContent(),/50 分钟，18:20 完成/);
    await study.getByRole("button",{name:"任务",exact:true}).click();
    const choose=modal.locator("#example-break");
    for(const [value,time,minutes] of [["5","17:55","25"],["15","18:45","75"]]){
      await choose.selectOption(value);
      assert.ok((await study.locator(".chart-range").textContent()).includes(time));
      assert.deepEqual(await study.locator(".chart-number").allTextContents(),
        ["90 分钟","60 分钟","30 分钟","30 分钟",minutes+" 分钟"]);
    }
    await study.getByRole("button",{name:"原文",exact:true}).click();
    assert.match(await study.locator(".chart-original").innerText(),/18:15–18:45 背口语/);
    await page.setViewportSize({width:320,height:568});
    await page.addStyleTag({content:"#discussion-example *{font-size:18px!important}"});
    await study.getByRole("button",{name:"时段",exact:true}).click();
    assert.ok(await modal.evaluate(n=>n.scrollWidth<=n.clientWidth+1));
    await modal.getByRole("button",{name:"产品决策"}).click();
    assert.equal(await study.isVisible(),false);
    assert.equal(await study.locator(".answer-chart").count(),0);
    await modal.getByRole("button",{name:"学习日程"}).click();
    assert.equal(await choose.inputValue(),"15");
    assert.deepEqual(writes,[]);
    if(guest){
      assert.equal(await modal.locator("#example-use").isVisible(),false);
      await page.keyboard.press("Escape");
      await open.click();
      assert.equal(await study.isVisible(),false);
      assert.equal(await choose.inputValue(),"10");
      assert.deepEqual(writes,[]);
    }else{
      await modal.locator("#example-use").click();
      assert.match(await page.locator("#message-input").inputValue(),/请把背单词拆成三段。\n相邻两段之间休息 15 分钟/);
      assert.equal(await page.locator("#ai-consent").isVisible(),false);
      assert.equal(writes.some(url=>/team-runs|messages/.test(url)),false);
    }
    await page.close();
  }
});
