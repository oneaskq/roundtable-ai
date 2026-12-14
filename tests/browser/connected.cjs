// Browser -> Django test client -> real worker -> mocked model -> polling UI.
// A private pipe avoids opening ports, contacting services, or using saved keys.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const readline = require("node:readline");
const fs = require("node:fs");
const path = require("node:path");
const {root, origin, launch} = require("./isolated.cjs");

function bridge(guest,nativeOCR) {
  const win = process.platform === "win32";
  const local = path.join(root,".venv314",win ? "Scripts/python.exe" : "bin/python");
  const python = process.env.ROUNDTABLE_TEST_PYTHON || (fs.existsSync(local) ? local : win ? "python" : "python3");
  const child = spawn(python, ["-I","-B","-X","utf8",path.join(__dirname,"django_fixture.py"),
    ...(guest ? ["--guest"] : []), ...(nativeOCR ? ["--native-ocr"] : [])],
    {cwd:root,stdio:["pipe","pipe","pipe"],windowsHide:true});
  const pending = new Map();
  let seq = 0, failure = "", stopped = false;
  child.stderr.setEncoding("utf8");
  child.stderr.on("data", line => { failure = (failure + line).slice(-4000); });
  const done = new Promise(resolve => {
    function end(code) {
      stopped = true;
      for (const task of pending.values()) task.reject(new Error(failure || "Fixture stopped"));
      pending.clear();
      resolve(code);
    }
    child.once("error", e => { failure += e.message; end(1); });
    child.once("close", end);
  });
  const lines = readline.createInterface({input:child.stdout});
  lines.on("line", line => {
    let data;
    try { data = JSON.parse(line); }
    catch { failure += line; return; }
    const task = pending.get(data.id);
    if (!task) return;
    pending.delete(data.id);
    if (data.error) task.reject(new Error(failure || data.error));
    else task.resolve(data);
  });
  async function call(request) {
    if (stopped) throw new Error(failure || "Fixture unavailable");
    const id = ++seq;
    return new Promise((resolve,reject) => {
      pending.set(id,{resolve,reject});
      child.stdin.write(JSON.stringify({id,...request}) + "\n");
    });
  }
  return {
    call,
    async close() {
      child.stdin.end();
      const watchdog = setTimeout(() => child.kill(), 6000);
      try { assert.equal(await done,0,failure); }
      finally { clearTimeout(watchdog); }
    }
  };
}

async function session(t,{guest=false,nativeOCR=false}={}) {
  const django = bridge(guest,nativeOCR);
  const errors = [], traffic = [];
  let browser;
  t.after(async () => {
    try { await browser?.close(); }
    finally { await django.close(); }
    assert.deepEqual(errors,[]);
  });
  browser = await launch();
  const page = await browser.newPage({serviceWorkers:"block",viewport:{width:1280,height:820}});
  page.setDefaultTimeout(8500);
  if (browser.browserType().name() === "webkit") {
    // WebKit's route.postDataBuffer() omits file-part bytes. Let the browser's
    // Request implementation serialize the very same multipart body and
    // boundary before interception. Leave the live product upload unchanged.
    await page.addInitScript(() => {
      const send = window.fetch.bind(window);
      window.fetch = async (input, options) => {
        if (!(options?.body instanceof FormData)) return send(input,options);
        const request = new Request(input,options);
        return send(input,{...options,headers:request.headers,body:await request.arrayBuffer()});
      };
    });
  }
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/*",async route => {
    const req = route.request(), url = new URL(req.url());
    try {
      assert.equal(url.origin,origin);
      if (/^\/static\/[\w/-]+\.(js|css|png|svg)$/.test(url.pathname)) {
        return await route.fulfill({path:path.join(root,url.pathname)});
      }
      assert.ok(url.pathname === "/" || url.pathname.startsWith("/api/"),url.pathname);
      const res = await django.call({path:url.pathname+url.search,method:req.method(),headers:req.headers(),
        body:req.postDataBuffer()?.toString("base64") || ""});
      traffic.push([req.method(),url.pathname,res.status]);
      const body = Buffer.from(res.body,"base64");
      if (res.status >= 400) errors.push([req.method(),url.pathname,res.status,body.toString("utf8").slice(0,240)]);
      await route.fulfill({status:res.status,headers:res.headers,body});
    } catch(e) {
      if (!page.isClosed()) errors.push(e.message);
      await route.abort().catch(() => {});
    }
  });
  // The first fixture request waits for migrations in a fresh private database.
  // Keep that startup work separate from the interactive page-load deadline.
  await django.call({op:"stats"});
  await page.goto(origin);
  if (guest) await page.locator("#auth-form").waitFor();
  else {
    await page.locator("#message-input:enabled").waitFor();
    await page.locator("#discussion-mode").waitFor();
  }
  const stats = () => django.call({op:"stats"});
  const checkpoint = async (selector, expected) => {
    try { await page.locator(selector).first().waitFor(); }
    catch(e) {
      assert.fail(JSON.stringify({selector, stats:await stats(), errors, traffic:traffic.slice(-10),
        visible:(await page.locator("body").innerText()).slice(-540)}));
    }
    if (expected) assert.equal((await stats()).calls.length, expected);
  };
  return {page,stats,checkpoint};
}

test("real session: explicit consent, local arithmetic correction, scoped follow-up, saved JSON",async t => {
  const {page,stats,checkpoint} = await session(t);
  const ask = async text => {
    await page.locator("#message-input").fill(text);
    await page.locator("#send-message").click();
    await checkpoint("#ai-consent-confirm");
  };
  await ask("算一下（0.2＋0.1）× 2500 等于多少？");
  assert.match(await page.locator("#consent-audience").innerText(), /Low/);
  assert.equal((await stats()).calls.length,0);
  await page.locator("#ai-consent-confirm").click();
  await checkpoint(".team-chat-bubble:has-text('系统复算')",1);
  assert.match(await page.locator(".team-chat-bubble").last().innerText(), /750/);
  await ask("@Kimi 请给我三条建议，每条单独一行。");
  assert.equal(await page.locator("#consent-audience").innerText(),"Low · Kimi");
  await page.locator("#consent-current").check();
  await page.locator("#ai-consent-confirm").click();
  await checkpoint(".format-feedback button",2);
  const second = (await stats()).calls.at(-1);
  assert.deepEqual([second.provider,second.history,second.current],["kimi",1,true]);
  await page.locator(".format-feedback button").click();
  assert.match(await page.locator("#message-input").inputValue(), /^@Kimi .*列出 3 条/);
  assert.equal((await stats()).calls.length,2);
  await ask("@千问 把价格和名称放在一起，只输出 JSON。");
  await page.locator("#ai-consent-confirm").click();
  await checkpoint(".team-chat-bubble pre code",3);
  const expected = '{"price":0.1234567890123456789012345,"name":"**原文**"}';
  assert.equal(await page.locator(".team-chat-bubble pre code").innerText(),expected);
  assert.equal(await page.locator(".format-feedback button").count(),0);
  await page.reload();
  await checkpoint(".team-chat-bubble pre code",3);
  assert.equal(await page.locator(".team-chat-bubble pre code").innerText(),expected);
  assert.deepEqual((await stats()).runs.map(r => [r.status,r.calls_used,r.max_calls]),
    Array(3).fill(["completed",1,1]));
});

test("real session: answer review resumes only missing work after a failed parallel review",async t => {
  const {page,stats,checkpoint} = await session(t);
  const quote = "每月100元，6个月只要500元。";
  await page.setViewportSize({width:390,height:844});
  await page.locator("#review-starter").click();
  await page.locator("#review-original").fill("费用说明\n" + quote);
  await page.locator("#review-focus").fill("请复核报价的数字。");
  assert.equal((await stats()).calls.length,0);
  await page.locator("#review-start").click();
  await checkpoint("#resume-card",6);
  assert.match(await page.locator("#resume-card").innerText(),/已保存的 5 步/);
  assert.equal((await stats()).runs[0].status,"failed");
  await page.reload();
  await checkpoint("#resume-card",6);
  await page.locator("#request-reply").click();
  await checkpoint("#dialog-submit",6);
  assert.match(await page.locator("#form-dialog").innerText(), /暂停个人记忆/);
  await page.locator("#dialog-cancel").click();
  assert.equal((await stats()).calls.length,6);
  await page.locator("#request-reply").click();
  await page.locator("#dialog-submit").click();
  await checkpoint("article[data-report-id]",11);
  const result = await stats();
  assert.deepEqual(result.runs.map(r => [r.status,r.calls_used,r.max_calls]),[["completed",11,14]]);
  assert.deepEqual(result.calls.slice(6).map(c => c.step),
    ["review_p1","response_p1","response_p2","response_p3","synthesizer"]);
  assert.equal(await page.locator("#resume-card").isVisible(),false);
  assert.equal(await page.locator(".report-heading-title").innerText(),"审查结果");
  assert.match(await page.locator(".report-heading-meta").innerText(),/Max.*3 位成员/);
  assert.equal(await page.locator(".accepted-math").innerText(),"100 × 6 = 600");
  const report = page.locator("article[data-report-id]");
  const origin = report.locator(".review-summary-origin .review-passage");
  assert.equal(await origin.count(),1);
  await origin.locator("summary").press("Enter");
  assert.equal(await origin.locator("mark").textContent(),quote);
  assert.match(await report.locator(".review-comparison").innerText(),/500 元.*相差 100 元.*优惠/);
  assert.equal((await report.innerText()).split("100 × 6 = 600").length-1,1);
  const correction = page.locator(".accepted-change");
  await correction.locator("summary").click();
  assert.match(await correction.innerText(),/六个月费用为500元/);
  assert.match(await correction.innerText(),/输入数字和适用范围/);
  const passage = page.locator(".review-passage").first();
  await passage.locator("summary").click();
  assert.equal(await passage.locator("mark").textContent(),quote);
  const scroll = page.locator("#chat-scroll");
  await scroll.evaluate(e=>{e.scrollTop=0;});
  const latest = page.getByRole("button",{name:"查看最新消息"});
  await latest.waitFor();
  const box = await scroll.boundingBox();
  assert.ok((await latest.boundingBox()).y >= box.y + box.height);
  await latest.press("Enter");
  await page.waitForFunction(() => {
    const e = document.querySelector("#chat-scroll");
    return e.scrollHeight - e.scrollTop - e.clientHeight < 4;
  });
  assert.equal(await page.evaluate(() => document.body.scrollWidth <= innerWidth),true);
});

test("real session: High keeps the user's clarification, publishes once and prepares a follow-up", async t => {
  const {page,stats,checkpoint} = await session(t);
  const input = page.locator("#message-input");
  await input.fill("比较两种方案。方案 A 每月 100 元，共 6 个月，方案 B 更快但贵一些。总预算 1000 元。");
  await page.locator("#send-message").click();
  await checkpoint("#ai-consent-confirm");
  assert.equal(await page.locator("#consent-audience").innerText(),"High");
  await page.locator("#ai-consent-confirm").click();
  await checkpoint("#clarification-prompt");
  assert.match(await page.locator("#clarification-questions").innerText(),/成本和速度/);
  const paused = await stats();
  assert.equal(paused.runs[0].status,"awaiting_input");
  await page.reload();
  await checkpoint("#clarification-prompt",paused.calls.length);
  await input.fill("我最看重总成本。");
  await page.locator("#send-message").click();
  await checkpoint("article[data-report-id]");
  const finished = await stats();
  assert.equal(finished.runs[0].status,"completed");
  assert.equal(finished.calls.filter(c => c.step === "synthesizer").length,1);
  assert.equal(finished.calls.filter(c => c.step.startsWith("analysis_")).length,3);
  assert.equal(finished.calls.filter(c => c.step.startsWith("review_")).length,3);
  const summary = await page.locator(".report-preview").innerText();
  assert.match(summary,/我最看重总成本。/);
  assert.match(summary,/先核实费用/);
  assert.doesNotMatch(summary,/偏好尚未确定|核实费用和偏好/);
  assert.match(summary,/100 × 6 = 600/);
  const comparison = page.locator(".answer-comparison");
  assert.equal(await comparison.count(),1);
  assert.equal(await comparison.evaluate(el=>el.open),true);
  assert.deepEqual(await comparison.locator("tbody th").allTextContents(),["方案 A","方案 B"]);
  assert.match(await comparison.innerText(),/总价仍需向对方确认/);
  await comparison.locator("summary").click();
  assert.equal(await comparison.evaluate(el=>el.open),false);
  const title = page.locator(".report-heading-title");
  assert.equal(await title.innerText(),"圆桌结论");
  assert.match(await page.locator(".report-heading-meta").innerText(),/High.*3 位成员/);
  const fold = page.locator(".report-fold");
  const jump = page.locator(".report-jump");
  const visible = page.locator("#messages .team-chat-message:visible");
  const before = await visible.count();
  assert.ok(before >= 5);
  await fold.click();
  assert.equal(await fold.getAttribute("aria-expanded"), "false");
  assert.ok(await visible.count() < before);
  assert.ok(await page.locator("article[data-user-turn]").filter({hasText:"我最看重总成本。"}).isVisible());
  assert.equal(await jump.isVisible(),false);
  assert.equal(await page.locator("#messages .report-preview").isVisible(),true);
  await page.setViewportSize({width:320,height:680});
  await fold.press("Enter");
  assert.equal(await fold.getAttribute("aria-expanded"), "true");
  assert.equal(await visible.count(),before);
  assert.ok(await jump.evaluate(el => el === document.activeElement && el.getBoundingClientRect().top >= 0));
  await jump.press("Enter");
  assert.ok(await title.evaluate(el => el === document.activeElement && el.getBoundingClientRect().top >= 0));
  assert.equal(await page.evaluate(() => document.body.scrollWidth <= innerWidth),true);
  const next = page.locator(".report-questions .report-question").first();
  await next.click();
  assert.match(await input.inputValue(),/^引用第 1 份圆桌报告/);
  assert.equal((await stats()).calls.length,finished.calls.length);
});

test("real session: local search and memory limits match consent, message saving and worker scope",async t => {
  const {page,stats,checkpoint} = await session(t);
  const ask = async text => {
    await page.locator("#message-input").fill(text);
    await page.locator("#send-message").click();
    await checkpoint("#ai-consent-confirm");
    return page.locator("#consent-privacy").innerText();
  };
  const cancel = page.locator("#ai-consent-cancel");
  for (const question of ["请比较两个方案。不要联网。","仅依据我提供的材料，核验一下数字。",
                           "Compare those two offers. Do not use the web."]) {
    const notice = await ask(question);
    assert.match(notice,/不联网检索/);
    assert.match(notice,/暂停读取和学习个人记忆/);
    await cancel.click();
  }
  const privateOnly = await ask("比较两个实习。不要使用个人记忆。");
  assert.match(privateOnly,/自动检索/);
  assert.match(privateOnly,/暂停读取和学习个人记忆/);
  await cancel.click();
  const quoted = await ask("请比较“不要记住”与“别记录”两种说法的语气。");
  assert.doesNotMatch(quoted,/暂停读取和学习/);
  await cancel.click();
  assert.equal((await stats()).runs.length,0);
  const actual = await ask("@Kimi 我喜欢散步。不要联网。给我三条建议。");
  assert.match(actual,/暂停读取和学习/);
  await page.locator("#ai-consent-confirm").click();
  await checkpoint(".team-chat-bubble",1);
  const snapshot = await stats();
  assert.deepEqual(snapshot.scopes,[{pause:true,local:true}]);
  assert.equal(snapshot.notes,0);
  const restored = await ask("帮我比较两个方案");
  assert.match(restored,/自动检索/);
  assert.doesNotMatch(restored,/暂停读取和学习/);
  assert.match(await page.locator("#ai-consent-text").innerText(),/比较方案/);
  await cancel.click();
  assert.equal((await stats()).runs.length,1);
});

test("real session: a cross-model edit keeps the earlier punctuation and copies only the requested draft",async t => {
  const {page,stats,checkpoint} = await session(t);
  await page.setViewportSize({width:390,height:844});
  for (const [i,question] of [
    "@Kimi 写一条能直接发给书友的群通知。地点青禾书屋，周二下午三点。",
    "@DeepSeek 只把刚才通知里的青禾书屋改成青禾书屋二楼，保留其他文字。",
  ].entries()) {
    await page.locator("#message-input").fill(question);
    await page.locator("#send-message").click();
    await checkpoint("#ai-consent-confirm",i ? i : undefined);
    assert.equal(await page.locator("#consent-audience").innerText(),i ? "Low · DeepSeek" : "Low · Kimi");
    await page.locator("#ai-consent-confirm").click();
    await checkpoint(i ? ".sendable-text:has-text('书屋二楼')" : ".sendable-text:has-text('青禾书屋')",i+1);
  }
  const wanted = "各位书友，读书会改至周二下午三点，\n地点为青禾书屋二楼。";
  const card = page.locator(".sendable-draft").last();
  assert.equal(await card.locator(".sendable-text").textContent(),wanted);
  assert.doesNotMatch(await page.locator("#messages").innerText(), /周一下午/);
  assert.equal(await card.locator("mark.draft-change").textContent(), "二楼");
  const diff = card.locator(".draft-comparison");
  const summary = diff.locator("summary");
  const before = await summary.boundingBox();
  await summary.press("Enter");
  await page.waitForFunction(() => {
    const box = document.querySelector(".draft-comparison[open]")?.getBoundingClientRect();
    return box && box.bottom <= document.querySelector("#chat-scroll").getBoundingClientRect().bottom - 10;
  });
  assert.equal((await summary.boundingBox()).x,before.x);
  assert.deepEqual(await diff.locator("span").allTextContents(), ["青禾书屋","青禾书屋二楼"]);
  await page.evaluate(() => Object.defineProperty(navigator,"clipboard",
    {value:{writeText:async text => { window.copied = text; }}}));
  await card.getByRole("button",{name:"复制这段话",exact:true}).click();
  assert.equal(await page.evaluate(() => window.copied),wanted);
  await page.reload();
  await checkpoint(".sendable-text:has-text('书屋二楼')",2);
  assert.equal(await card.locator(".sendable-text").textContent(),wanted);
  assert.deepEqual((await stats()).calls.map(c=>c.provider),["kimi","deepseek"]);
  assert.equal(await page.evaluate(() => document.body.scrollWidth <= innerWidth),true);
});

test("real session: mobile attachment sheet adds a photo and a file, verifies text and keeps the chat draft",async t=>{
  const {page,stats,checkpoint}=await session(t);
  await page.setViewportSize({width:390,height:844});
  const text=page.locator("#message-input");await text.fill("这份报价是多少？");
  await page.locator("#sources-open").click();
  const [chooser]=await Promise.all([page.waitForEvent("filechooser"),page.locator("#source-camera").click()]);
  await chooser.setFiles([{name:"quote.png",mimeType:"image/png",buffer:Buffer.from("isolated OCR stub")}]);
  await checkpoint(".source-row");
  assert.match(await page.locator("#sources-status").innerText(),/已提取图片文字/);
  await page.locator(".source-name").first().click();
  await checkpoint("#source-preview-content:has-text('120')");
  await page.locator("#source-preview-back").click();
  await page.locator("#source-file").setInputFiles([{name:"note.txt",mimeType:"text/plain",buffer:Buffer.from("只在工作日使用")}]);
  await checkpoint(".source-row:nth-child(2)");
  assert.equal(await page.locator(".source-row input:checked").count(),2);
  await page.locator("#sources-done").click();
  assert.equal(await page.locator(".source-chip").count(),2);
  assert.equal(await text.inputValue(),"这份报价是多少？");
  assert.equal((await stats()).calls.length,0);
  await page.locator("#send-message").click();
  await checkpoint("#ai-consent-confirm");
  assert.equal(await page.locator("#consent-audience").innerText(),"High");
  assert.match(await page.locator("#consent-scope").innerText(),/2 份/);
  assert.equal((await stats()).calls.length,0);
});

test("real session: email signup checks both entries locally, rotates CSRF, opens the workspace",async t => {
  const {page,checkpoint,stats}=await session(t,{guest:true});
  const sent=[];
  page.on("request",req=>{
    if(req.url().endsWith("/api/auth/register")) sent.push(Object.keys(req.postDataJSON()).sort());
  });
  await page.setViewportSize({width:360,height:800});
  await page.locator("#tab-register").click();
  await page.locator("#auth-email").fill("signup@example.test");
  await page.locator("#auth-password").fill("demo-试试-Two-Fields-42");
  await page.locator("#auth-password-confirm").fill("demo-试试-Two-Fields-43");
  await page.locator("#auth-submit").click();
  assert.equal(await page.locator("#auth-password-confirm").getAttribute("aria-invalid"),"true");
  assert.deepEqual(sent,[]);
  await page.locator("#auth-password-confirm").fill("demo-试试-Two-Fields-42");
  await page.locator("#auth-password-confirm-toggle").click();
  await page.locator("#auth-submit").click();
  await checkpoint("#discussion-mode",0);
  assert.deepEqual(sent,[["display_name","email","password"]]);
  for (const selector of ["#auth-password","#auth-password-confirm"]) {
    assert.equal(await page.locator(selector).inputValue(),"");
    assert.equal(await page.locator(selector).getAttribute("type"),"password");
  }
  const saved=page.waitForResponse(r=>r.url().endsWith("/api/drafts") && r.request().method()==="POST");
  await page.locator("#message-input").fill("注册后的第一份本地测试草稿");
  assert.ok((await saved).ok());
  assert.deepEqual((await stats()).calls,[]);
});

test("real session: direct charts use the one answer, respect plain text and survive reload",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const {fees,trend}=require("../fixtures/answer_charts.json");
  const ask=async input=>{
    await page.locator("#message-input").fill("@Kimi "+input);
    await page.locator("#send-message").click();
    await page.locator("#ai-consent-confirm").click();
  };
  await page.setViewportSize({width:390,height:844});
  await ask(fees.request);
  await checkpoint(".team-chat-bubble .chart-bars",1);
  assert.deepEqual(await page.locator(".chart-number").allTextContents(),["99 元/月","159 元/月","229 元/月"]);
  const first=page.locator(".answer-chart[data-kind=bars]").first();
  const rendered=await first.locator(".chart-fill").evaluateAll(nodes=>nodes.map(n=>n.offsetWidth));
  assert.ok(rendered[0]>0 && Math.abs(rendered[0]/rendered[2]-99/229)<.01);
  await page.evaluate(() => Object.defineProperty(navigator,"clipboard",
    {value:{writeText:async text => { window.copied = text; }}}));
  await page.getByRole("button",{name:"复制回复",exact:true}).first().click();
  assert.equal(await page.evaluate(() => window.copied),fees.reply);
  await first.getByRole("button",{name:"原文"}).click();
  assert.match(await first.innerText(),/标准版：159元\/月/);
  await ask(trend.request);
  await checkpoint(".team-chat-bubble .chart-trend",2);
  assert.equal(await first.getAttribute("data-view"),"text");
  await page.locator(".chart-value").first().click();
  assert.match(await page.locator(".chart-trend-readout").innerText(),/110 人/);
  await ask("只要文字，不要图表。"+fees.request);
  await page.waitForFunction(()=>document.querySelectorAll(".team-chat-bubble").length>=3 &&
    [...document.querySelectorAll(".team-chat-bubble")].at(-1).innerText.includes("标准版：159元/月"));
  await page.reload();
  await checkpoint(".chart-bars",3);
  assert.equal(await page.locator(".answer-chart").count(),2);
  assert.equal(await page.locator(".team-chat-bubble").last().locator(".answer-chart").count(),0);
  await ask(fees.request+"\n基础版：99元/月\n标准版：169元/月\n进阶版：229元/月");
  await checkpoint(".team-chat-bubble .chart-warning",4);
  const last=page.locator(".team-chat-bubble").last();
  assert.match(await last.locator(".chart-warning").innerText(),/标准版.*169 元\/月.*159 元\/月/);
  assert.match(await last.innerText(),/标准版：159元\/月/);
  assert.equal(await last.locator(".answer-chart").count(),0);
  assert.equal((await stats()).runs.length,4);
});

test("real session: High displays all eleven time blocks once, preserves report text and totals",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const {schedule}=require("../fixtures/answer_charts.json");
  await page.setViewportSize({width:390,height:844});
  await page.locator("#discussion-mode").click();
  await page.locator("#mode-menu").getByText("High",{exact:true}).click();
  await page.locator("#message-input").fill(schedule.request);
  await page.locator("#send-message").click();
  await page.locator("#ai-consent-confirm").click();
  await checkpoint(".report-content .chart-agenda");
  const count=(await stats()).calls.length;
  const timings=(await stats()).calls.filter(c=>["clarifier","synthesizer"].includes(c.step));
  assert.deepEqual(timings.map(c=>c.minutes),[210,210]);
  assert.equal(await page.locator(".answer-chart").count(),1);
  assert.equal(await page.locator(".chart-slot").count(),11);
  assert.equal(await page.locator(".chart-slot[data-color=rest]").count(),5);
  const card=page.locator(".answer-chart");
  assert.match(await card.innerText(),/任务 3 小时 30 分.*休息 50 分/);
  await card.getByRole("button",{name:"任务",exact:true}).click();
  assert.equal(await card.locator(".chart-bar").count(),5);
  assert.deepEqual(await card.locator(".chart-number").allTextContents(),
    ["90 分钟","60 分钟","30 分钟","30 分钟","50 分钟"]);
  await card.getByRole("button",{name:"原文"}).press("Enter");
  assert.ok(schedule.reply.includes(await card.locator(".chart-original").innerText()));
  await page.reload();
  await checkpoint(".report-content .chart-agenda",count);
  await page.locator(".report-details > summary").click();
  assert.equal(await page.locator(".report-details").getAttribute("open"),"");
  assert.equal((await stats()).calls.filter(c=>c.step==="synthesizer").length,1);
  await page.evaluate(() => Object.defineProperty(navigator,"clipboard",
    {value:{writeText:async text => { window.copied = text; }}}));
  await page.getByRole("button",{name:"复制完整报告",exact:true}).click();
  const copied=await page.evaluate(()=>window.copied);
  assert.ok(copied.includes(schedule.reply));
  assert.doesNotMatch(copied,/chart-|切换时间安排|任务 3 小时 30 分/);
  await page.locator(".report-menu > summary").click();
  await page.getByRole("button",{name:"选择一段追问"}).click();
  const block=page.locator(".report-followup-option").filter({hasText:"14:30–14:40"});
  assert.equal(await block.count(),1);
  const quote=await block.innerText();
  assert.ok(schedule.reply.includes(quote));
  await block.click();
  await page.waitForFunction(q=>document.querySelector("#message-input").value.includes(q),quote);
  assert.equal((await stats()).calls.length,count);
});

test("real session: correct OCR separately, recover the edit, keep the original, and send only the selected correction",async t=>{
  const {page,checkpoint,stats}=await session(t);
  await page.setViewportSize({width:390,height:844});
  const input=page.locator("#message-input");
  await input.fill("@Kimi 请核对我校正的报价，工作日每小时多少钱？");
  await page.locator("#sources-open").click();
  await page.locator("#source-album-input").setInputFiles({name:"周末报价.png",mimeType:"image/png",buffer:Buffer.from("isolated OCR stub")});
  await checkpoint(".source-name");
  await page.locator(".source-name").click();
  await page.locator("#source-correct").click();
  const correction=page.locator("#source-correction");
  const save=page.locator("#source-correction-save");
  assert.match(await correction.inputValue(),/120/);
  assert.equal(await save.isDisabled(),true);
  const corrected="报价单：工作日每小时 123 元。";
  await correction.fill(corrected);
  await page.locator("#source-preview-back").click();
  await page.locator(".source-name").click();
  await page.getByRole("button",{name:"继续校正"}).click();
  assert.equal(await correction.inputValue(),corrected);
  await save.click();
  await checkpoint(".source-row:nth-child(2)",0);
  assert.equal(await page.locator(".source-row input:checked").count(),1);
  assert.match(await page.locator(".source-row:has(input:checked)").innerText(),/校正/);
  assert.equal(await page.locator(".source-row:first-child input").isChecked(),false);
  await page.locator(".source-name").first().click();
  await checkpoint("#source-preview-content:has-text('120')");
  await page.locator("#source-preview-back").click();
  await page.locator(".source-name").last().click();
  await checkpoint("#source-preview-content:has-text('123')");
  const again=page.getByRole("button",{name:"再次校正",exact:true});
  await again.click();
  assert.equal(await correction.inputValue(),corrected);
  await correction.fill("不要保留临时内容");
  await page.locator("#source-correction-cancel").click();
  await again.click();
  assert.equal(await correction.inputValue(),corrected);
  await correction.fill("报价单：工作日每小时 125 元。");
  await save.click();
  await checkpoint(".source-row:nth-child(3)",0);
  assert.equal(await page.locator(".source-row input:checked").count(),1);
  assert.match(await page.locator(".source-row:has(input:checked)").innerText(),/校正2/);
  await page.locator(".source-name").nth(1).click();
  await checkpoint("#source-preview-content:has-text('123')");
  await page.locator("#source-preview-back").click();
  await page.locator(".source-name").last().click();
  await checkpoint("#source-preview-content:has-text('125')");
  await page.locator("#sources-done").click();
  assert.equal(await page.locator(".source-chip").count(),1);
  await page.locator("#send-message").click();
  await checkpoint("#ai-consent-confirm",0);
  assert.match(await page.locator("#consent-scope").innerText(),/1 份/);
  await page.locator("#ai-consent-confirm").click();
  await checkpoint(".team-chat-bubble:has-text('125')",1);
  assert.equal((await stats()).calls[0].only_corrected,true);
});

// Optional, since a working Chinese OCR language pack is host-specific.
if (process.env.ROUNDTABLE_TEST_NATIVE_OCR === "1") {
  test("native OCR: a large Chinese schedule reaches the real local recognizer after compression",async t=>{
    const {page,stats}=await session(t,{nativeOCR:true});
    await page.setViewportSize({width:390,height:844});
    await page.locator("#sources-open").click();
    const rows=["14:00 - 14:30   背单词","14:30 - 14:40   休息","14:40 - 15:40   复习语法",
      "15:40 - 15:50   休息","15:50 - 16:20   背单词","任务总时长 120 分钟"];
    const before=await page.evaluate(async lines=>{
      const canvas=document.createElement("canvas");
      canvas.width=2200;canvas.height=1510;
      const ctx=canvas.getContext("2d"),image=ctx.createImageData(canvas.width,canvas.height);
      let seed=21;
      for (let i=0;i<image.data.length;i+=4) {
        seed=(Math.imul(seed,1664525)+1013904223)>>>0;
        for (let k=0;k<3;k++) image.data[i+k]=236+((seed>>>(8*k))&15);
        image.data[i+3]=255;
      }
      ctx.putImageData(image,0,0);
      ctx.scale(1.7,1.7);
      ctx.fillStyle="#151515";ctx.font='bold 58px "Microsoft YaHei",sans-serif';
      ctx.fillText("下午学习安排",70,103);
      ctx.font='46px "Microsoft YaHei",sans-serif';
      lines.forEach((text,i)=>ctx.fillText(text,70,200+95*i));
      const blob=await new Promise(finish=>canvas.toBlob(finish,"image/png"));
      const picker=document.querySelector("#source-album-input"), data=new DataTransfer();
      data.items.add(new File([blob],"学习安排.png",{type:blob.type}));
      picker.files=data.files;
      picker.dispatchEvent(new Event("change",{bubbles:true}));
      return blob.size;
    },rows);
    assert.ok(before>2097152);
    const source=page.locator(".source-name");
    await source.waitFor({timeout:50000});
    assert.equal(await source.innerText(),"学习安排.jpg");
    await source.click();
    const text=page.locator("#source-preview-content");
    await text.filter({hasText:"120"}).waitFor();
    const actual=(await text.innerText()).replace(/\s+/g,"").replace(/[-–]/g,"–");
    for(const line of rows) assert.ok(actual.includes(line.replace(/\s+/g,"").replace("-","–")),actual);
    assert.deepEqual((await stats()).calls,[]);
  });
}

test("real session: time conflicts stay visible after reload, no chart or rewrite",async t=>{
  const {page,checkpoint,stats}=await session(t);
  await page.setViewportSize({width:320,height:690});
  await page.locator("#message-input").fill("@Kimi 帮我安排阅读、休息和口语。");
  await page.locator("#send-message").click();
  await page.locator("#ai-consent-confirm").click();
  const bubble=page.locator(".team-chat-bubble").last();
  for(const reload of [false,true]){
    if(reload) await page.reload();
    await checkpoint(".team-chat-bubble .chart-warning",1);
    assert.match(await bubble.locator(".chart-warning").innerText(),/时间需要核对[\s\S]*重叠了 5 分钟/);
    assert.match(await bubble.innerText(),/14:25–14:40 休息/);
    assert.equal(await bubble.locator(".answer-chart").count(),0);
    assert.equal(await page.evaluate(()=>document.body.scrollWidth<=innerWidth),true);
    assert.equal((await stats()).calls.length,1);
  }
});
