// Browser -> Django test client -> real worker -> mocked model -> polling UI.
// A private pipe avoids opening ports, contacting services, or using saved keys.
const {test} = require("node:test");
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const readline = require("node:readline");
const fs = require("node:fs");
const path = require("node:path");
const {root, origin, appPath, launch} = require("./isolated.cjs");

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

async function session(t,{guest=false,nativeOCR=false,expectStaleAnswer=false}={}) {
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
      if (/^\/static\/[\w/-]+\.(js|css|png|svg|webp)$/.test(url.pathname)) {
        return await route.fulfill({path:path.join(root,url.pathname)});
      }
      assert.ok(["/", appPath, "/download/"].includes(url.pathname) || url.pathname.startsWith("/api/"),url.pathname);
      const res = await django.call({path:url.pathname+url.search,method:req.method(),headers:req.headers(),
        body:req.postDataBuffer()?.toString("base64") || ""});
      traffic.push([req.method(),url.pathname,res.status]);
      const body = Buffer.from(res.body,"base64");
      if (res.status >= 400) {
        if (expectStaleAnswer && res.status === 409 && req.method() === "POST" &&
            JSON.parse(body.toString("utf8")).code === "previous_answer_changed") expectStaleAnswer = false;
        else errors.push([req.method(),url.pathname,res.status,body.toString("utf8").slice(0,240)]);
      }
      await route.fulfill({status:res.status,headers:res.headers,body});
    } catch(e) {
      if (!page.isClosed()) errors.push(e.message);
      await route.abort().catch(() => {});
    }
  });
  // The first fixture request waits for migrations in a fresh private database.
  // Keep that startup work separate from the interactive page-load deadline.
  await django.call({op:"stats"});
  await page.goto(origin + appPath);
  if (guest) await page.locator("#guest-home").waitFor();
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
  const presentation = async slides => Buffer.from((await django.call({op:"presentation",slides})).file, "base64");
  const officeOriginals = async (shares=false) => {
    const {id, ...originals} = await django.call({op:"office_originals", shares});
    for (const input of Object.values(originals)) input.buffer = Buffer.from(input.buffer,"base64");
    return originals;
  };
  return {page,stats,checkpoint,presentation,officeOriginals};
}

test("real session: math: one local renderer, intact LaTeX on copy, selection and reload",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const by=s=>page.locator(s);
  const assets=[];
  page.on("request",r=>{if(r.url().includes("temml"))assets.push(new URL(r.url()).pathname)});
  await page.setViewportSize({width:390,height:844});
  assert.ok(await page.evaluate(()=>!window.temml));
  await page.evaluate(()=>{
    window.violations=[];
    document.addEventListener("securitypolicyviolation",e=>window.violations.push(e.violatedDirective));
    Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.copied=text}}});
  });
  await by("#message-input").fill("用配方法推导一元二次方程的求根公式，举例验算两个根。");
  await by("#send-message").click();
  await by("#ai-consent-confirm").click();
  await checkpoint(".message-equation math",1);
  assert.equal((await stats()).calls[0].tex_guide,true);
  assert.deepEqual(assets,["/static/temml-0141.js"]);
  assert.equal(await by(".message-formula math").count(),13);
  assert.equal(await by(".formula-copy").count(),2);
  const formula="x_{1,2}=\\frac{-b\\pm\\sqrt{b^2-4ac}}{2a}";
  await by(".formula-copy").nth(1).click();
  assert.equal(await page.evaluate(()=>window.copied),formula);
  await by(".message-grid .chart-copy").click();
  assert.ok((await page.evaluate(()=>window.copied)).includes("$x_1=2$\t$2^2-5\\times2+6=0$"));
  await by(".message-equation").nth(1).evaluate(n=>{
    n.scrollIntoView({block:"center",behavior:"instant"});
    const range=document.createRange();
    range.selectNodeContents(n.querySelector("mfrac").firstElementChild);
    const s=getSelection();s.removeAllRanges();s.addRange(range);
    document.dispatchEvent(new Event("selectionchange"));
  });
  await by(".selection-followup").click();
  assert.equal(await by("#quote-passage").textContent(),"$$"+formula+"$$");
  await by("#remove-quote").click();
  assert.deepEqual(await page.evaluate(()=>window.violations),[]);
  assert.ok(await page.evaluate(()=>document.body.scrollWidth<=innerWidth));
  await page.reload();
  await checkpoint(".message-equation math",1);
  assert.equal(await by(".message-formula math").count(),13);
  assert.equal(await by(".is-display").nth(1).getAttribute("data-tex"),"$$"+formula+"$$");
});

test("math: long equations pan within one line, code, prices and unsupported commands stay literal",async t=>{
  const {page,stats}=await session(t);
  const by=s=>page.locator(s);
  await page.setViewportSize({width:320,height:680});
  await page.emulateMedia({reducedMotion:"reduce"});
  const insert=async src=>page.evaluate(s=>{
    const host=document.createElement("section");
    host.id="math-check";
    host.className="team-chat-bubble";
    host.append(window.RoundtableMessage.render(s));
    // A pending conversation refresh can still update the actual home
    // title. Mount test content beside the live controls, preserving them.
    document.querySelector("#chat-empty").prepend(host);
  },src);
  const long=Array.from({length:17},(_,i)=>"x_{"+(i+1)+"}^2").join("+")+"=1";
  const literal=["全价 $120，优惠价 $99。","`$x_{1}$`","$$\\href{https://unused.invalid/}{abc}$$",
    "\\[\\includegraphics{test}\\]","$$\\gdef\\x{1}$$","$$\\frac{1}$$","\\(未结束"];
  await insert(["$$"+long+"$$","| 绝对值 | 数值 |\n|---|---|\n| $|x|$ | $x^2$ |",...literal].join("\n\n"));
  const panel=by("#math-check");
  await panel.locator(".formula-pan.right").waitFor();
  assert.equal(await panel.locator("math").count(),3);
  assert.equal(await panel.locator("table tbody td").count(),2);
  assert.equal(await panel.locator("code").innerText(),"$x_{1}$");
  const displayed=await panel.textContent();
  for(const text of [literal[0],...literal.slice(2)])assert.ok(displayed.includes(text),text);
  assert.equal(await panel.locator("a,img,script,iframe").count(),0);
  const slot=panel.locator(".is-typeset.is-display .formula-scroll");
  assert.equal(await slot.getAttribute("tabindex"),"0");
  await panel.locator(".formula-pan.right").click();
  await panel.locator(".formula-pan.left").waitFor();
  assert.ok(await slot.evaluate(n=>n.scrollLeft>0));
  await panel.locator(".formula-pan.left").click();
  await panel.locator(".formula-pan.left").waitFor({state:"hidden"});
  assert.ok(await slot.evaluate(n=>n.scrollLeft<2));
  assert.ok(await page.evaluate(()=>document.body.scrollWidth<=innerWidth));
  assert.equal((await stats()).calls.length,0);
});

test("math: no network renderer fallback or missing content when the local asset is unavailable",async t=>{
  const {page,stats}=await session(t);
  let loads=0;
  await page.route("**/static/temml-0141.js",async route=>{loads++;await route.abort()});
  const source="\\(x^2\\) 和 \\(y^2\\)";
  await page.evaluate(s=>{
    const host=document.createElement("section");
    host.id="math-fallback";
    host.append(window.RoundtableMessage.render(s));
    document.querySelector("#chat-empty").prepend(host);
  },source);
  await page.waitForLoadState("networkidle");
  assert.equal(await page.locator("#math-fallback").textContent(),source);
  assert.equal(await page.locator("#math-fallback math").count(),0);
  assert.equal(loads,1);
  assert.equal((await stats()).calls.length,0);
});

test("math: wrong literals are corrected before publication and follow-ups use the adjacent original",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const by=s=>page.locator(s);
  const ask=async (text,selector,n)=>{
    await by("#message-input").fill(text);
    await by("#send-message").click();
    await by("#ai-consent-confirm").click();
    await checkpoint(selector,n);
  };
  await ask("算一下 1/2 + 2/3",'.message-formula[data-tex*="{7}{6}"] math',1);
  assert.equal((await stats()).calls[0].math.result,"7/6");
  assert.equal(await by(".sendable-copy").count(),0);
  await ask("解方程：2x + 3 = 7",'.message-formula[data-tex*="x=2"] math',2);
  await ask("解方程 x²-5x+6=0",'.message-formula[data-tex*="x-2"] math',3);
  await ask("把这两个根代回去验算",'.message-formula[data-tex*="3^2-5"] math',4);
  const {calls}=await stats();
  assert.equal(calls[3].provider,calls[2].provider);
  assert.equal(calls[3].previous_math.expression,"x²-5x+6=0");
  assert.deepEqual(calls[3].previous_math.real_roots,["2","3"]);
  await page.reload();
  await checkpoint('.message-formula[data-tex*="{7}{6}"] math',4);
  assert.equal(await by('.message-formula[data-tex*="x=2"] math').count(),1);
});

test("real session: code reader holds the current line, copy and quote use the original code only",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const by=s=>page.locator(s);
  await page.setViewportSize({width:320,height:650});
  await page.evaluate(()=>Object.defineProperty(navigator,"clipboard",{value:{writeText:async value=>window.copied=value}}));
  await by("#message-input").fill("@Kimi 用 Python 汇总各科用时，算出学习计划的结束时间。用一个下午的安排举例。");
  await by("#send-message").click();await by("#ai-consent-confirm").click();
  await checkpoint(".message-code-block",1);
  assert.equal((await stats()).calls[0].code_guide,true);
  const card=by(".message-code-block"), pre=card.locator(":scope > pre");
  const head=card.locator(":scope > .message-code-header"), source=await pre.locator("code").textContent();
  const zoom=head.locator(".code-zoom"), reader=by("dialog.code-viewer");
  const scroll=by("#chat-scroll");
  assert.equal(await pre.locator(".code-line").count(),36);
  await by("#message-input").fill("这一步为什么有必要？");
  await scroll.evaluate(n=>{
    n.scrollTop+=n.querySelector(".message-code-block").getBoundingClientRect().top-n.getBoundingClientRect().top+315;
  });
  const firstVisible=()=>head.evaluate(h=>{
    const top=h.getBoundingClientRect().bottom;
    return Array.from(h.nextElementSibling.querySelectorAll(".code-line")).findIndex(n=>n.getBoundingClientRect().bottom>=top+1)+1;
  });
  const before=await firstVisible();
  assert.ok(before>=10);
  // Playwright's automatic scroll-into-view can shift a sticky header by
  // the scroll-padding before pointerdown. Click its actual visible center.
  const pressHeader=async button=>{
    const {x,y}=await button.evaluate(n=>{
      const r=n.getBoundingClientRect(), x=r.x+r.width/2, y=r.y+r.height/2;
      if (!n.contains(document.elementFromPoint(x,y))) throw Error("Sticky control obscured");
      return {x,y};
    });
    await page.mouse.click(x,y);
  };
  assert.ok(await head.evaluate(h=>Math.abs(h.getBoundingClientRect().top-h.closest("#chat-scroll").getBoundingClientRect().top)<2));
  await pre.evaluate(n=>n.scrollLeft=125);
  await pressHeader(head.locator(".message-code-wrap"));
  assert.equal(await firstVisible(),before);
  assert.ok(await pre.evaluate(n=>n.scrollWidth<=n.clientWidth+1));
  await pressHeader(head.locator(".message-code-wrap"));
  assert.ok(await pre.evaluate(n=>Math.abs(n.scrollLeft-125)<2));
  await pressHeader(zoom);await reader.waitFor();
  const field=reader.getByRole("spinbutton",{name:"转到代码行"});
  const line=n=>reader.locator('[data-line="'+n+'"]');
  const visible=n=>line(n).evaluate(el=>{
    const box=el.getBoundingClientRect(), region=el.closest("pre").getBoundingClientRect();
    return box.bottom>=region.top && box.top<region.bottom;
  });
  assert.equal(Number(await field.inputValue()),before);
  assert.ok(await visible(before));
  await reader.locator(".message-code-copy").click();
  assert.equal(await page.evaluate(()=>window.copied),source);
  assert.equal(await reader.locator("code").textContent(),source);
  await field.fill("99");
  assert.equal(await field.getAttribute("aria-invalid"),"true");
  assert.ok(await reader.locator(".code-quote").isDisabled());
  await field.fill("3");await field.press("Enter");
  assert.ok(await reader.locator(".code-quote").isDisabled());
  await field.fill("30");await field.press("Enter");
  assert.ok(await visible(30));
  await reader.locator(".message-code-wrap").click();
  assert.ok(await visible(30));
  await page.keyboard.press("Escape");await reader.waitFor({state:"detached"});
  assert.ok(await zoom.evaluate(n=>n===document.activeElement));
  assert.equal(await firstVisible(),before);
  await zoom.click();
  await field.fill("8");await field.press("Enter");
  await line(10).click();
  assert.equal(await field.inputValue(),"10");
  await reader.locator(".code-quote").click();
  await checkpoint("#composer-quote",1);
  assert.equal(await by("#quote-passage").textContent(),source.split("\n")[9].trim());
  assert.equal(await by("#message-input").inputValue(),"这一步为什么有必要？");
  await by("#remove-quote").click();
  await zoom.click();await reader.waitFor();
  await field.fill("8");await field.press("Enter");
  await line(8).evaluate(n=>{
    const r=document.createRange();r.setStartBefore(n);r.setEndAfter(n.nextElementSibling);
    const s=getSelection();s.removeAllRanges();s.addRange(r);
    document.dispatchEvent(new Event("selectionchange"));
  });
  await reader.getByRole("button",{name:"引用选段"}).click();
  await checkpoint("#composer-quote",1);
  assert.equal(await by("#quote-passage").textContent(),source.split("\n").slice(7,9).join("\n").trim());
  assert.equal(await page.evaluate(()=>document.body.scrollWidth<=innerWidth),true);
  assert.equal((await stats()).calls.length,1);
});

test("real session: code line references survive a short follow-up but never cross current-only",async t=>{
  const {page,stats,checkpoint}=await session(t);
  const by=s=>page.locator(s);
  const ask=async(text,selector,expected,current=false)=>{
    await by("#message-input").fill(text);
    await by("#send-message").click();
    if(current) await by("#consent-current").check();
    await by("#ai-consent-confirm").click();
    await checkpoint(selector,expected);
  };
  await ask("@Kimi 用 Python 汇总各科用时，算出学习计划的结束时间。用一个下午的安排举例。",".message-code-block",1);
  await ask("上面代码第 8 行是什么意思？",".team-chat-bubble:has-text('遍历每条学习记录')",2);
  await ask("那第 10 行呢？",".team-chat-bubble:has-text('避免把负时长加进统计')",3);
  const {calls}=await stats();
  assert.deepEqual(calls.map(c=>c.provider),["kimi","kimi","kimi"]);
  assert.equal(calls[1].code_line.text,"    for name, minutes in rows:");
  assert.equal(calls[2].code_line.answer_turns_back,2);
  assert.equal(calls[2].code_line.text.trim(),'raise ValueError("学习时长不能为负")');
  await ask("第 11 行代码是什么意思？",".team-chat-bubble:has-text('请贴上要解释的那一行')",4,true);
  const last=(await stats()).calls.at(-1);
  assert.equal(last.history,1);
  assert.equal(last.current,true);
  assert.equal(last.code_line,null);
});

test("real session: share ring, legend, table and text are views of the same original amounts",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const by=s=>page.locator(s);
  await page.setViewportSize({width:390,height:844});
  await page.evaluate(()=>Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.copied=text}}}));
  await by("#message-input").fill("看看本月生活开支的构成。房租：1800元，餐饮：1080元，交通：450元，日用品：270元。");
  await by("#send-message").click();
  assert.match(await by("#consent-audience").innerText(),/^Low/);
  assert.match(await by("#ai-consent-text").innerText(),/所列 4 项合计 3,600 元/);
  await by("#ai-consent-confirm").click();
  await checkpoint(".share-ring",1);
  assert.equal((await stats()).calls[0].share_guide,true);
  const checked=(await stats()).calls[0].part_values;
  assert.equal(checked.total,"3600");
  assert.deepEqual(checked.items.map(i=>i.percent),["50%","30%","12.5%","7.5%"]);
  const card=by(".answer-chart").first();
  const selected=async(label,pct,host=card)=>{
    assert.equal(await host.locator(".share-center .share-name").textContent(),label);
    assert.equal(await host.locator(".share-center .share-fraction").textContent(),pct);
    assert.equal(await host.locator('.share-choice[aria-pressed=true] .share-label').textContent(),label);
  };
  await selected("房租","50%");
  assert.match(await card.locator(".share-total").innerText(),/3,600 元/);
  assert.deepEqual(await card.locator(".share-percent").allTextContents(),["50%","30%","12.5%","7.5%"]);
  const ring = card.locator(".share-ring svg");
  await ring.evaluate(n=>n.scrollIntoView({block:"center",behavior:"instant"}));
  const {x,y,width,height}=await ring.boundingBox();
  for (const [side,label,pct] of [[-1,"餐饮","30%"],[1,"房租","50%"]]) {
    await page.mouse.click(x+width*(.5+side*56/152),y+height/2);
    await selected(label,pct);
  }
  const last = card.locator(".share-choice").last();
  await last.click();
  await selected("日用品","7.5%");
  await last.press("ArrowUp");
  await selected("交通","12.5%");
  await card.locator(".chart-zoom").click();
  const dialog=by("dialog.chart-viewer");
  await selected("交通","12.5%",dialog);
  await page.keyboard.press("Escape");
  await dialog.waitFor({state:"detached"});
  await card.locator(".chart-copy").click();
  assert.equal(await page.evaluate(()=>window.copied),
    "项目\t元\t占比\n房租\t1800\t50%\n餐饮\t1080\t30%\n交通\t450\t12.5%\n日用品\t270\t7.5%");
  await card.locator("button[data-view=plot]").click();
  assert.equal(await card.locator(".chart-bar").count(),4);
  await card.locator("button[data-view=text]").click();
  assert.match(await card.locator(".chart-original").innerText(),/房租：1800元[\s\S]+日用品：270元/);
  await card.locator("button[data-view=share]").click();
  await selected("交通","12.5%");
  assert.equal((await stats()).calls.length,1);
});

test("real session: share of study time can switch to elapsed time locally and during the next question",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const {schedule}=require("../fixtures/answer_charts.json");
  const by=s=>page.locator(s);
  await page.setViewportSize({width:320,height:680});
  await page.evaluate(()=>Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.copied=text}}}));
  const ask=async (text,n)=>{
    await by("#message-input").fill(text);
    await by("#send-message").click();
    await checkpoint("#ai-consent-confirm",n);
    assert.equal(await by("#consent-audience").innerText(),"Low · Kimi",text);
  };
  await ask("@Kimi "+schedule.request,0);
  await by("#ai-consent-confirm").click();
  await checkpoint(".answer-chart",1);
  const card=by(".answer-chart").first();
  await card.locator("button[data-view=share]").click();
  assert.equal(await card.locator(".share-fraction").textContent(),"42.9%");
  assert.equal(await card.locator(".share-choice").count(),4);
  await card.locator(".share-toggle input").check();
  assert.equal(await card.locator(".share-choice").count(),5);
  assert.equal(await card.locator(".share-fraction").textContent(),"34.6%");
  await card.locator(".chart-copy").click();
  assert.match(await page.evaluate(()=>window.copied),/^任务\t分钟\t占比\n背单词\t90\t34\.6%[\s\S]*\n休息\t50\t19\.2%$/);
  await card.locator(".chart-zoom").click();
  assert.equal(await by("dialog.chart-viewer .share-toggle input").isChecked(),true);
  assert.equal(await by("dialog.chart-viewer .share-fraction").textContent(),"34.6%");
  await page.keyboard.press("Escape");
  await by("dialog.chart-viewer").waitFor({state:"detached"});
  for(const [n,question,expected,key] of [[1,"背单词占学习时间的百分之多少？","42.9%","tasks"],[2,"那算上休息呢？","34.6%","elapsed"]]) {
    await ask(question,n);
    const reason=by("#ai-consent-text");
    assert.ok((await reason.innerText()).includes(expected),await reason.innerText());
    await by("#consent-current").check();
    assert.equal(await reason.innerText(),"模型看不到上一张时间表。");
    await by("#consent-current").uncheck();
    assert.ok((await reason.innerText()).includes(expected));
    assert.equal((await stats()).calls.length,n);
    await by("#ai-consent-confirm").click();
    await checkpoint(".team-chat-bubble:has-text('"+expected+"'):has-text('不符')",n+1);
    assert.match(await by(".team-chat-bubble").last().innerText(),/模型给出的 30% 与表中记录不符/);
    const call=(await stats()).calls.at(-1);
    assert.equal(call.provider,"kimi");
    assert.equal(call.recap_prompt,true);
    assert.deepEqual(call.recap.share,{label:"背单词",minutes:90,[key]:expected});
    if(n===1) {
      await page.reload();
      await checkpoint(".team-chat-bubble:has-text('42.9%'):has-text('不符')",2);
    }
  }
});

test("real session: answer tools find and quote original text across view changes, preserving the draft",async t=>{
  const {page,stats,checkpoint}=await session(t);
  const source = require("../fixtures/answer_charts.json").schedule;
  const by=s=>page.locator(s);
  const role=name=>page.getByRole("button",{name,exact:true});
  await page.setViewportSize({width:390,height:844});
  await page.evaluate(()=>Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.copied=text}}}));
  await by("#message-input").fill("@Kimi "+source.request);
  await by("#send-message").click();
  await by("#ai-consent-confirm").click();
  await checkpoint(".answer-chart",1);
  const tools=role("更多回答操作");
  await by("#message-input").fill("已经在写的问题");
  await tools.click();
  const menu=by("dialog.answer-options");
  await menu.waitFor();
  assert.equal(await tools.getAttribute("aria-expanded"),"true");
  assert.equal(await menu.locator(".answer-option").count(),3);
  await page.keyboard.press("End");
  assert.ok(await role("评价这个回答").evaluate(n=>n===document.activeElement));
  await page.keyboard.press("ArrowDown");
  assert.ok(await role("查找原文").evaluate(n=>n===document.activeElement));
  await page.keyboard.press("Enter");
  const doc=by("dialog.answer-reader"), input=doc.locator("input"), paper=doc.locator(".answer-read-body");
  await doc.waitFor();
  assert.equal(await paper.textContent(),source.reply);
  assert.ok(await doc.evaluate(n=>n.scrollWidth<=n.clientWidth));
  await input.fill("背单词");
  const count=source.reply.split("背单词").length-1;
  assert.equal(await doc.locator("mark").count(),count);
  assert.equal(await doc.locator(".answer-hit-count").textContent(),"1 / "+count);
  await input.press("Shift+Enter");
  assert.equal(await doc.locator(".answer-hit-count").textContent(),count+" / "+count);
  await role("下一处").click();
  assert.equal(await doc.locator(".answer-hit-count").textContent(),"1 / "+count);
  await input.fill(".*");
  assert.equal(await doc.locator(".answer-hit-count").textContent(),"无结果");
  assert.ok(await role("下一处").isDisabled());
  await input.fill("14:00");
  await role("复制全文").click();
  assert.equal(await page.evaluate(()=>window.copied),source.reply);
  await page.setViewportSize({width:320,height:650});
  await role("全选").click();
  await role("复制选段").click();
  assert.equal(await page.evaluate(()=>window.copied),source.reply);
  await paper.locator("mark").first().evaluate(n=>{
    const r=document.createRange();r.selectNodeContents(n);
    const s=getSelection();s.removeAllRanges();s.addRange(r);
  });
  await page.waitForFunction(()=>document.querySelector(".answer-read-caption").textContent==="已选 5 字");
  await role("引用选段").click();
  await doc.waitFor({state:"detached"});
  await by("#composer-quote").waitFor();
  assert.equal(await by("#quote-snippet").textContent(),"14:00");
  assert.equal(await by("#message-input").inputValue(),"已经在写的问题");
  assert.equal(await tools.getAttribute("aria-expanded"),"false");
  assert.equal((await stats()).calls.length,1);
});

test("real session: answer menus return focus and keep notes and feedback linked to their original reply",async t=>{
  const {page,stats,checkpoint}=await session(t);
  const by=s=>page.locator(s);
  const role=name=>page.getByRole("button",{name,exact:true});
  await by("#message-input").fill("@Kimi "+require("../fixtures/answer_charts.json").schedule.request);
  await by("#send-message").click();await by("#ai-consent-confirm").click();
  await checkpoint(".share-ring,.answer-chart",1);
  const more=role("更多回答操作");
  const open=async()=>{
    await more.click();
    await by(".answer-options[open]").waitFor();
  };
  await open();
  const rect=await by(".answer-options").boundingBox();
  assert.ok(rect.y>=0 && rect.x>=0 && rect.y+rect.height<=820 && rect.x+rect.width<=1280);
  await page.keyboard.press("Escape");
  await by(".answer-options").waitFor({state:"detached"});
  assert.ok(await more.evaluate(n=>document.activeElement===n));
  await open();
  await page.mouse.click(8,8);
  await by(".answer-options").waitFor({state:"detached"});
  assert.equal(await more.getAttribute("aria-expanded"),"false");
  await open();
  await role("评价这个回答").click();
  const form=by("#form-dialog");
  await form.waitFor();
  await form.locator("input[value=evidence]").check();
  await by("#dialog-submit").click();
  await form.waitFor({state:"hidden"});
  assert.equal(await by(".answer-actions[data-rated]").count(),1);
  await open();
  assert.equal(await role("修改反馈 · 依据更清楚").getAttribute("aria-pressed"),"true");
  await role("保存到决策复盘").click();
  await form.waitFor();
  await form.locator("#dialog-fields textarea,#dialog-fields input").first().fill("我会试试三次分开背单词。");
  await by("#dialog-submit").click();
  await form.waitFor({state:"hidden"});
  assert.equal(await by(".answer-actions[data-saved][data-rated]").count(),1);
  await page.reload();
  await checkpoint(".answer-actions[data-saved][data-rated]",1);
  await open();
  await role("修改复盘记录").click();
  await form.waitFor();
  assert.equal(await form.locator("#dialog-fields textarea,#dialog-fields input").first().inputValue(),"我会试试三次分开背单词。");
  await by("#dialog-close").click();
  await open();
  await role("修改反馈 · 依据更清楚").click();
  await form.locator("input[value='']").check();
  await by("#dialog-submit").click();
  await form.waitFor({state:"hidden"});
  assert.equal(await by(".answer-actions[data-saved]:not([data-rated])").count(),1);
  assert.equal((await stats()).calls.length,1);
});

test("real session: row quotation keeps source headers and omits every unchosen row from a current-only question",async t=>{
  const {page,stats,checkpoint}=await session(t);
  const by=s=>page.locator(s);
  await page.setViewportSize({width:320,height:680});
  const input=by("#message-input");
  await input.fill("@Kimi 用表格比较四处自习地点，列出骑行时间、开放时间、插座、环境和费用。用虚构数据演示。");
  await by("#send-message").click();
  await by("#ai-consent-confirm").click();
  await checkpoint(".message-grid .table-zoom",1);
  const draft="@千问 按这行记录，这里开放到几点？";
  await input.fill(draft);
  await by(".message-grid .table-zoom").click();
  const viewer=by("dialog.table-viewer[open]");
  assert.equal(await viewer.locator(".table-quote").count(),4);
  await viewer.getByRole("button",{name:"引用第 2 行和表头"}).click();
  await by("#composer-quote").waitFor();
  assert.equal(await input.inputValue(),draft);
  const raw="| 地点 | 骑行时间 | 开放时间 | 插座 | 环境 | 费用 |\n|---|---:|---|---|---|---:|\n| 社区书房 | 8 分钟 | 09:00–21:30 | 有 | 较安静 | 免费 |";
  assert.equal(await by("#quote-passage").textContent(),raw);
  assert.match(await by("#quote-snippet").textContent(),/^社区书房 · 8 分钟 · 09:00–21:30/);
  await page.reload();
  await checkpoint("#composer-quote",1);
  assert.equal(await by("#quote-passage").textContent(),raw);
  assert.equal(await input.inputValue(),draft);
  await by("#send-message").click();
  await by("#consent-current").check();
  assert.equal(await by("#consent-audience").innerText(),"Low · 千问");
  const visible=await by("#consent-question-text").textContent();
  assert.match(visible,/社区书房/);
  assert.doesNotMatch(visible,/校图书馆|江畔咖啡|星光自习室/);
  await by("#ai-consent-confirm").click();
  await checkpoint(".team-chat-bubble:has-text('按你引用的这一行')",2);
  const call=(await stats()).calls[1];
  assert.deepEqual([call.provider,call.history,call.current,call.quoted,call.quote_guard],["qwen",1,true,raw,true]);
  assert.match(await by(".message-quote .quote-preview").textContent(),/^社区书房/);
});

test("real session: table fields stay literal and the closing time cannot come from a different row",async t=>{
  const {page,stats,checkpoint}=await session(t);
  const by=s=>page.locator(s);
  const send=async(text,n)=>{
    await by("#message-input").fill(text);
    await by("#send-message").click();
    await checkpoint("#ai-consent-confirm",n);
    assert.equal(await by("#consent-audience").innerText(),"Low · Kimi",text);
    await by("#ai-consent-confirm").click();
  };
  await send("@Kimi 用表格比较四处自习地点，列出骑行时间、开放时间、插座、环境和费用。用虚构数据演示。",0);
  await checkpoint(".message-grid",1);
  await send("第二行第三列写了什么？",1);
  await checkpoint(".team-chat-bubble:has-text('社区书房的开放时间是 09:00–21:30')",2);
  assert.deepEqual((await stats()).calls.at(-1).cell,
    {column:3,heading:"开放时间",value:"09:00–21:30",requested:"value",example:true});
  await send("第二行几点关门？",2);
  await checkpoint(".team-chat-bubble:has-text('模型给出的 22:00')",3);
  const reply=by(".team-chat-bubble").last();
  assert.match(await reply.innerText(),/按上一张示例表，社区书房的开放时间是 09:00–21:30。模型给出的 22:00 与表中记录不符/);
  assert.equal(await reply.locator(".sendable-draft").count(),0);
  assert.equal((await stats()).calls.at(-1).cell.requested,"end");
});

test("real session: progress wakeups coalesce after background and offline without resubmitting the question", async t => {
  const {page,checkpoint,stats} = await session(t);
  const by = selector => page.locator(selector);
  await page.evaluate(() => {
    const send = window.fetch.bind(window);
    const trace = window.progressTrace = {posts:0, reads:0, hidden:false, connected:true};
    Object.defineProperty(document, "hidden", {get:() => trace.hidden, configurable:true});
    Object.defineProperty(navigator, "onLine", {get:() => trace.connected, configurable:true});
    window.wake = (hidden,online) => {
      trace.hidden = hidden;
      trace.connected = online;
      document.dispatchEvent(new Event("visibilitychange"));
      window.dispatchEvent(new Event(online ? "online" : "offline"));
    };
    window.fetch = async (input,options) => {
      const url = String(input);
      if (url.endsWith("/collaborate")) {
        trace.posts++;
        const receipt = await send(input,options);
        await new Promise(resolve => { window.giveReceipt = resolve; });
        return receipt;
      }
      if (/\/status\?/.test(url)) {
        trace.reads++;
        if (trace.reads === 1) {
          await new Promise(resolve => { window.failRead = resolve; });
          throw new TypeError("Network lost");
        }
        const result = await send(input,options);
        if (trace.reads === 2) await new Promise(resolve => { window.showRead = resolve; });
        return result;
      }
      return send(input,options);
    };
  });
  await by("#message-input").fill("算一下（0.2＋0.1）× 2500 等于多少？");
  await by("#send-message").click();
  await by("#ai-consent-confirm").click();
  await page.waitForFunction(() => Boolean(window.giveReceipt));
  await page.evaluate(() => {
    window.wake(false,true);
    window.wake(true,true);
    window.giveReceipt();
  });
  await checkpoint("#team-progress-text:visible:not(:has-text('正在提交'))",1);
  await page.waitForTimeout(1120);
  const reads = () => page.evaluate(() => window.progressTrace.reads);
  assert.equal(await reads(),0);
  await page.evaluate(() => window.wake(false,false));
  await checkpoint("#team-progress-text:has-text('不会重复发送')",1);
  assert.equal(await by("#team-wait-mark").isVisible(),false);
  await page.waitForTimeout(1070);
  assert.equal(await reads(),0);
  await page.evaluate(() => window.wake(false,true));
  await page.waitForFunction(() => Boolean(window.failRead));
  await page.evaluate(() => {
    window.wake(false,false);
    window.wake(false,true);
    window.failRead();
  });
  await page.waitForFunction(() => Boolean(window.showRead));
  await page.evaluate(() => {
    window.wake(false,true);
    window.wake(false,true);
    window.dispatchEvent(new PageTransitionEvent("pageshow",{persisted:true}));
  });
  await page.waitForTimeout(600);
  assert.equal(await reads(),2);
  await page.evaluate(() => window.showRead());
  await checkpoint(".team-chat-bubble:has-text('系统复算')",1);
  assert.equal(await by("#team-progress").isVisible(),false);
  assert.equal(await by("#reply-feedback-text").isVisible(),false);
  await page.evaluate(() => window.wake(false,true));
  await page.waitForTimeout(135);
  assert.equal(await reads(),2);
  assert.equal(await page.evaluate(() => window.progressTrace.posts),1);
  assert.equal((await stats()).calls.length,1);
});

test("real session: mobile answer actions distinguish a drag from a tap, and large match counts stay bounded", async t=>{
  const {page,stats,checkpoint}=await session(t);
  await page.setViewportSize({width:320,height:640});
  const by=s=>page.locator(s);
  const role=name=>page.getByRole("button",{name,exact:true});
  const text="示例 ".repeat(2300)+"结尾";
  await by("#message-input").fill("@Kimi "+require("../fixtures/answer_charts.json").schedule.request);
  await by("#send-message").click();
  await by("#ai-consent-confirm").click();
  await checkpoint(".answer-chart",1);
  await page.evaluate(text=>{
    const owner=document.querySelector("#messages .answer-menu-trigger");
    const content=owner.closest("article").querySelector("[data-quotable]");
    owner.replaceWith(window.RoundtableAnswerTools.trigger({source:text,content},()=>[]));
  },text);
  await by("#message-input").fill("还未发送");
  const more=role("更多回答操作");
  await more.click();
  const dialog=by(".answer-options");
  await dialog.waitFor();
  const swipe=async (locator,dx,dy)=>{
    const pointer={pointerType:"touch",pointerId:3,isPrimary:true,bubbles:true};
    await locator.dispatchEvent("pointerdown",{...pointer,clientX:66,clientY:208});
    await locator.dispatchEvent("pointerup",{...pointer,clientX:66+dx,clientY:208+dy});
  };
  await swipe(role("查找原文"),0,100);
  await swipe(dialog.locator(".picker-grip"),104,78);
  assert.equal(await dialog.isVisible(),true);
  await swipe(dialog.locator(".picker-grip"),2,99);
  await dialog.waitFor({state:"detached"});
  assert.ok(await more.evaluate(n=>n===document.activeElement));
  await more.click();
  await role("查找原文").click();
  const query=by(".answer-find");
  await query.fill("示例");
  await query.press("Shift+Enter");
  assert.equal(await by(".answer-hit-count").textContent(),"2300 / 2300");
  assert.equal(await by(".answer-read-body mark").count(),1);
  assert.equal(await by(".answer-read-body").textContent(),text);
  assert.ok(await by(".answer-read-body").evaluate(n=>n.scrollTop>0));
  await query.press("Enter");
  assert.equal(await by(".answer-hit-count").textContent(),"1 / 2300");
  await role("全选").click();
  assert.ok(await role("选段过长").isDisabled());
  await page.keyboard.press("Escape");
  await by(".answer-reader").waitFor({state:"detached"});
  assert.equal(await by("#message-input").inputValue(),"还未发送");
  assert.equal((await stats()).calls.length,1);
});

test("real session: file a conversation into a first project, then detach without losing the draft", async t => {
  const {page,checkpoint} = await session(t);
  const by = selector => page.locator(selector);
  const click = selector => by(selector).click();
  const startMove = async () => {
    await click("#conversation-menu > summary");
    await click("#organize-current");
    await click("#chat-actions [data-action=move]");
  };
  await by("#message-input").fill("我的阅读计划");
  await click("#send-message");
  await click("#ai-consent-save");
  await checkpoint("#conversation-list .conversation-row",0);
  await by("#message-input").fill("还要安排半小时练习");
  await startMove();
  assert.equal(await by("#dialog-title").textContent(),"新建项目并移入");
  await by("#dialog-fields [name=title]").fill("阅读与练习");
  await click("#dialog-submit");
  await checkpoint("#sidebar-projects summary:has-text('阅读与练习')",0);
  assert.equal(await by("#project-title").textContent(),"阅读与练习");
  assert.equal(await by("#message-input").inputValue(),"还要安排半小时练习");
  await startMove();
  await by("#dialog-fields select").selectOption({value:""});
  await click("#dialog-submit");
  await by("#form-dialog").waitFor({state:"hidden"});
  assert.ok(await by("#project-title").isHidden());
  assert.equal(await by("#message-input").inputValue(),"还要安排半小时练习");
  await click("#sidebar-projects summary");
  await checkpoint("#sidebar-projects .project-start",0);
  assert.equal(await by("#sidebar-projects .conversation-row").count(),0);
});

test("real session: organize chats in place, pin, rename and move across desktop and mobile", async t => {
  const {page,stats,checkpoint} = await session(t);
  const by = selector => page.locator(selector);
  const click = selector => by(selector).click();
  await click("#new-project");
  await by("#dialog-fields [name=title]").fill("英语学习");
  await click("#dialog-submit");
  await checkpoint("#sidebar-projects summary:has-text('英语学习')");
  await click("#new-conversation");
  const question = "安排今天的复习计划";
  await by("#message-input").fill(question);
  await click("#send-message");
  await click("#ai-consent-save");
  await checkpoint("#conversation-list .conversation-row",0);
  await by("#message-input").fill("未发送的追问");
  await click("#conversation-menu > summary");
  await click("#organize-current");
  await checkpoint("#chat-actions [data-action=pin]:focus");
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("Enter");
  const revised = "周二 · 四项复习任务";
  await by("#dialog-fields [name=title]").fill(revised);
  await click("#dialog-submit");
  await checkpoint("#conversation-list .conversation-item:has-text('周二')");
  assert.equal(await by("#conversation-title").textContent(),revised);
  await click("#conversation-list .conversation-tools");
  await click("#chat-actions [data-action=pin]");
  await checkpoint("#pinned-list .conversation-tools:focus");
  assert.equal(await by("#conversation-list .conversation-row").count(),0);
  assert.equal(await by("#message-input").inputValue(),"未发送的追问");
  await click("#new-conversation");
  await by("#message-input").fill("这是新对话的草稿");
  await click("#pinned-list .conversation-tools");
  await click("#chat-actions [data-action=move]");
  await by("#dialog-fields select").selectOption({label:"英语学习"});
  await click("#dialog-submit");
  await checkpoint("#pinned-list .conversation-tools:focus");
  await click("#sidebar-projects summary");
  await checkpoint("#sidebar-projects .conversation-item:has-text('周二')",0);
  assert.equal(await by("#message-input").inputValue(),"这是新对话的草稿");
  await click("#search-open");
  await by("#conversation-search").fill("四项复习");
  await click("#search-results .conversation-item");
  await checkpoint("#messages:has-text('安排今天的复习计划')");
  assert.equal(await by("#message-input").inputValue(),"未发送的追问");
  await page.setViewportSize({width:375,height:812});
  await page.reload();
  await checkpoint("#message-input:enabled");
  await click("#menu-toggle");
  await click("#pinned-list .conversation-tools");
  assert.equal(await by("#pin-title").innerText(),"取消置顶");
  assert.equal(await by("#move-title").innerText(),"更改所属项目");
  await by("#chat-actions").evaluate(dialog => Promise.allSettled(dialog.getAnimations().map(a => a.finished)));
  const rect = await by("#chat-actions").boundingBox();
  assert.ok(rect.x >= 0 && rect.y > 0 && rect.width <= 375 && Math.abs(rect.y+rect.height-812)<2, JSON.stringify(rect));
  await click("#chat-actions [data-action=pin]");
  await checkpoint("#conversation-list .conversation-tools:focus");
  assert.equal(await by("#sidebar-pinned").isVisible(),false);
  await click("#conversation-list .conversation-item");
  await checkpoint("#conversation-menu > summary",0);
  assert.equal(await by("#composer-project option:checked").textContent(),"英语学习");
  assert.equal((await stats()).calls.length,0);
});

test("real session: search jumps to the matching message and leaves the latest draft and history intact",async t=>{
  const {page,checkpoint}=await session(t);
  const by=selector=>page.locator(selector);
  const input=by("#message-input");
  const save=async (body,index)=>{
    await input.fill(body);
    await by("#send-message").click();
    await by("#ai-consent-save").click();
    await checkpoint("#messages .message.user:nth-of-type("+index+")",0);
  };
  const needle="归档[A]+";
  await save("整理一份读书会笔记",1);
  await save("把周三的读书会排到 <b>六点</b>，"+needle+" 后发给小组。",2);
  await save("这段用于把前面的消息推到屏幕以外。\n".repeat(62),3);
  await by("#new-conversation").click();
  await input.fill("明天要保留的草稿");
  await page.setViewportSize({width:320,height:650});
  await by("#menu-toggle").click();
  await by("#search-open").click();
  await checkpoint(".search-group:has-text('最近对话')",0);
  const search=by("#conversation-search");
  const sent=[];
  page.on("request",r=>{
    if (r.url().includes("/conversations/search")) sent.push([r.method(),new URL(r.url()).search,r.postDataJSON().q]);
  });
  await search.evaluate(node=>{
    node.value="临时输入";
    node.dispatchEvent(new InputEvent("input",{bubbles:true,isComposing:true}));
  });
  await page.waitForTimeout(200);
  assert.equal(sent.length,0);
  await search.fill(needle);
  await checkpoint(".search-excerpt mark",0);
  assert.deepEqual(sent,[["POST","",needle]]);
  assert.equal(await by(".search-excerpt mark").textContent(),needle);
  assert.equal(await by(".search-excerpt b").count(),0);
  assert.equal(await by("#search-results").evaluate(n=>n.scrollWidth<=n.clientWidth+1),true);
  await by("#search-clear").click();
  assert.equal(await search.inputValue(),"");
  await checkpoint("#conversation-search:focus",0);
  await checkpoint(".search-group:has-text('最近对话')",0);
  assert.equal(await by("#search-clear").isVisible(),false);
  await search.fill(needle);
  await checkpoint(".search-excerpt mark",0);
  await search.press("ArrowDown");
  await by("#search-results .conversation-item:focus").press("Enter");
  await checkpoint("#messages .search-landing:focus",0);
  assert.match(await by("#messages .search-landing").textContent(),/归档\[A\]\+/);
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  const position=await by("#messages .search-landing").evaluate(item=>{
    const view=document.querySelector("#chat-scroll");
    const y=item.getBoundingClientRect().top-view.getBoundingClientRect().top;
    return {y,height:view.clientHeight,remaining:view.scrollHeight-view.scrollTop-view.clientHeight};
  });
  assert.ok(position.y>=0&&position.y<position.height&&position.remaining>250,JSON.stringify(position));
  assert.equal(await by("#conversation-search").inputValue(),"");
  await by("#mobile-new").click();
  assert.equal(await input.inputValue(),"明天要保留的草稿");
});

test("real session: a delayed answer keeps a newer rename, pin, project and draft", async t => {
  const {page,checkpoint} = await session(t);
  const by = selector => page.locator(selector);
  const click = selector => by(selector).click();
  await page.evaluate(() => {
    const send = window.fetch.bind(window);
    window.fetch = async (input,options) => {
      const response = await send(input,options);
      if (/\/status\?/.test(String(input)) && !window.releaseFirstAnswer) {
        await new Promise(resolve => { window.releaseFirstAnswer = resolve; });
      }
      return response;
    };
  });
  await by("#message-input").fill("算一下（0.2＋0.1）× 2500 等于多少？");
  await click("#send-message");
  await click("#ai-consent-confirm");
  await page.waitForFunction(() => Boolean(window.releaseFirstAnswer));
  const organize = async action => {
    await click("#conversation-menu > summary");
    await click("#organize-current");
    await click("#chat-actions [data-action=" + action + "]");
  };
  await organize("rename");
  await by("#dialog-fields [name=title]").fill("核对计算");
  await click("#dialog-submit");
  await checkpoint("#conversation-list .conversation-item:has-text('核对计算')",1);
  await organize("pin");
  await checkpoint("#pinned-list .conversation-item:has-text('核对计算')",1);
  await organize("move");
  await by("#dialog-fields [name=title]").fill("复习笔记");
  await click("#dialog-submit");
  await checkpoint("#project-title:has-text('复习笔记')",1);
  await by("#message-input").fill("给我保留的追问");
  await page.evaluate(() => window.releaseFirstAnswer());
  await checkpoint(".team-chat-bubble:has-text('系统复算')",1);
  assert.equal(await by("#message-input").inputValue(),"给我保留的追问");
  assert.equal(await by("#conversation-title").textContent(),"核对计算");
  assert.equal(await by("#project-title").textContent(),"复习笔记");
  await click("#conversation-menu > summary");
  await click("#organize-current");
  assert.equal(await by("#pin-title").innerText(),"取消置顶");
  assert.equal(await by("#move-title").innerText(),"更改所属项目");
});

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
  await page.evaluate(()=>Object.defineProperty(navigator,"clipboard",
    {value:{writeText:async text=>{window.copied=text;}}}));
  await comparison.getByRole("button",{name:"复制对照表"}).click();
  assert.match(await page.evaluate(()=>window.copied),
    /^方案\t取舍\t适用条件或未知项\n方案 A\t.+\t.+\n方案 B\t.+\t总价仍需向对方确认。\n说明\t/);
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
  await fold.click();
  await title.evaluate(n=>{window.previousReportTitle=n;});
  await input.fill("@Kimi 用表格列出两种阅读方法。");
  await page.locator("#send-message").click();
  await page.locator("#ai-consent-confirm").click();
  await checkpoint(".message-table td:has-text('复述')",finished.calls.length+1);
  assert.ok(await title.evaluate(n=>n===window.previousReportTitle));
  assert.equal(await comparison.evaluate(el=>el.open),false);
  assert.equal(await fold.getAttribute("aria-expanded"),"false");
  assert.equal(await jump.count(),1);
  assert.equal(await jump.isVisible(),false);
  assert.equal(await fold.evaluate(n=>n.getAttribute("aria-controls").split(" ").every(id=>
    document.getElementById(id)?.hidden)),true);
  await fold.click();
  assert.ok(await jump.evaluate(n=>n===document.activeElement));
  await jump.press("Enter");
  assert.ok(await title.evaluate(n=>n===document.activeElement));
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
  assert.match(privateOnly,/暂停读取和学习个人记忆。消息仍保存在当前对话/);
  await cancel.click();
  for(const normal of ["请比较“不要记住”与“别记录”两种说法的语气。","别记错时间，不要保存文件。","Don't save it as a PDF."]){
    assert.doesNotMatch(await ask(normal),/暂停读取和学习/);
    await cancel.click();
  }
  for(const optOut of ["请别把这个记下来。","不用记录。","不要保存这些信息。","Don’t save any of this."]){
    assert.match(await ask(optOut),/暂停读取和学习个人记忆。消息仍保存在当前对话/);
    await cancel.click();
  }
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

test("real session: find, correct and remove personal notes without sending search terms or losing a draft", async t => {
  const {page,stats,checkpoint} = await session(t);
  const traffic = [];
  page.on("request", req => traffic.push(new URL(req.url()).pathname));
  const by = selector => page.locator(selector);
  const open = async (mobile=false) => {
    if (mobile) await by("#menu-toggle").click();
    await by(".account-settings summary").click();
    await by("button[data-view=memories]").click();
    await checkpoint(".memory-total");
  };
  await by("#message-input").fill("@Kimi 我叫小林。我的专业是中文。我的母语是日语。");
  await by("#send-message").click();
  await by("#ai-consent-save").click();
  await checkpoint("#conversation-list .conversation-row");
  await by("#message-input").fill("等会继续写的内容");
  await open();
  const list = by(".memory-list"), rows = list.locator("li");
  const search = page.getByRole("searchbox",{name:"搜索记忆"});
  const source = page.getByRole("combobox",{name:"记忆来源"});
  const toggle = page.getByRole("switch",{name:"跨对话记忆"});
  const changes = () => traffic.filter(path=>path.startsWith("/api/memories"));
  const fields = by("#dialog-fields [name=content]");
  const save = async () => {
    await by("#dialog-submit").click();
    await by("#form-dialog").waitFor({state:"hidden"});
  };
  assert.equal(await rows.count(),3);
  const before = changes().length;
  await search.fill("专业");
  await source.selectOption("conversation");
  assert.equal(await rows.count(),1);
  assert.equal(await rows.locator("mark").innerText(),"专业");
  assert.equal(changes().length,before);
  await rows.getByRole("button",{name:"修改记忆"}).click();
  assert.equal(await fields.inputValue(),"我的专业是中文");
  await fields.fill("我的专业是数学");
  await save();
  assert.equal(await rows.count(),0);
  assert.equal(await search.inputValue(),"专业");
  await source.selectOption("manual");
  assert.equal(await rows.count(),1);
  assert.match(await rows.innerText(),/专业是数学[\s\S]*手动保存/);
  await page.setViewportSize({width:320,height:650});
  await toggle.uncheck();
  await checkpoint("#memory-policy:has-text('已暂停')");
  await by(".memory-add").click();
  const note = "社团[小组]的例会要提前一天通知\n" + "阅读".repeat(80);
  await fields.fill(note);
  await save();
  assert.equal(await rows.count(),4);
  assert.equal(await search.inputValue(),"");
  assert.equal(await source.inputValue(),"");
  await search.fill("[小组]");
  assert.equal(await rows.count(),1);
  assert.equal(await rows.locator(".memory-text").textContent(),note);
  assert.ok(await by("#memories-view").evaluate(v => v.scrollWidth<=v.clientWidth+1));
  const remove = rows.getByRole("button",{name:"删除记忆"});
  await remove.click();
  assert.equal(await by(".memory-confirm p").textContent(),note);
  await by("#dialog-close").click();
  assert.equal((await stats()).notes,4);
  await remove.click();
  await save();
  assert.equal(await rows.count(),0);
  assert.equal((await stats()).notes,3);
  assert.equal(await toggle.isChecked(),false);
  await page.setViewportSize({width:1280,height:820});
  await by("#return-chat").click();
  assert.equal(await by("#message-input").inputValue(),"等会继续写的内容");
  assert.equal(await by("#memories-view").innerText(),"");
  await open();
  assert.equal(await toggle.isChecked(),false);
  assert.equal(await rows.count(),3);
  assert.equal((await stats()).calls.length,0);
});

test("real session: excluding history survives saving, reloading and a member change for one round",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const ask=async text=>{
    await page.locator("#message-input").fill(text);
    await page.locator("#send-message").click();
    await checkpoint("#ai-consent-confirm");
    return page.locator("#consent-scope").innerText();
  };
  await ask("@Kimi 给我两条写作建议");
  await page.locator("#ai-consent-confirm").click();
  await checkpoint(".team-chat-bubble",1);
  assert.doesNotMatch(await ask("请翻译“不要参考之前的对话”"),/按你的要求/);
  await page.locator("#ai-consent-cancel").click();
  assert.match(await ask("@Kimi 请忽略上文，给我两条摄影建议"),/按你的要求，只发送当前问题。.*不带历史/);
  assert.equal(await page.locator("#consent-history").isVisible(),false);
  assert.equal(await page.locator("#consent-window").isVisible(),false);
  await page.locator("#ai-consent-save").click();
  await checkpoint("#request-reply:visible",1);
  await page.reload();
  await checkpoint("#request-reply:visible",1);
  await page.locator("#request-reply").click();
  await checkpoint("#ai-consent-confirm");
  const preview=page.locator("#consent-question");
  assert.ok(await preview.isVisible());
  await preview.locator("summary").click();
  assert.equal(await preview.locator("p").innerText(),"@Kimi 请忽略上文，给我两条摄影建议");
  await preview.locator("summary").click();
  await page.locator("#consent-audience").click();
  await page.locator("#mode-menu").getByText("DeepSeek",{exact:false}).first().click();
  assert.match(await page.locator("#consent-scope").innerText(),/按你的要求，只发送当前问题/);
  assert.match(await page.locator("#consent-privacy").innerText(),/不联网检索。暂停读取和学习个人记忆/);
  await page.locator("#ai-consent-confirm").click();
  await page.locator(".team-chat-bubble").nth(1).waitFor();
  const snapshot=await stats();
  assert.equal(snapshot.calls.length,2);
  assert.equal(snapshot.calls[1].current,true);
  assert.equal(snapshot.calls[1].history,1);
  assert.deepEqual(snapshot.scopes[1],{pause:true,local:true});
  assert.equal(await page.locator(".message.user").count(),2);
  assert.match(await ask("@Kimi 再简练一点"),/将发送本次对话/);
  await page.locator("#ai-consent-cancel").click();
});

test("real session: a compact introduction survives either-or questions and shares only requested fields",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const input=page.locator("#message-input"), send=page.locator("#send-message");
  await input.fill("@Kimi 我叫小林，主修金融，母语是汉语。");
  await send.click();
  await page.locator("#ai-consent-save").click();
  await checkpoint("#conversation-list .conversation-row");
  assert.equal((await stats()).notes,3);
  let count=0;
  for(const [question,answer,fields] of [
    ["我的专业是英语还是日语","我主修金融",["profile-major"]],
    ["我的名字和母语分别是什么","我叫小林",["profile-name","profile-native"]],
    ["@DeepSeek 我的专业是化学。别记","本轮看不到相关信息",[]],
    ["@DeepSeek 我的名字和母语分别是什么？别用你对我的记忆","本轮看不到相关信息",[]],
    ["我的专业和母语分别是什么","我主修金融",["profile-major","profile-native"]],
    ["我的名字和母语分别是什么","本轮看不到相关信息",[]],
  ]){
    await page.locator("#new-conversation").click();
    await page.locator("#chat-empty").waitFor();
    if(!fields.length && !question.startsWith("@")){
      await page.locator("#composer-options > summary").click();
      await page.locator("#pause-memory").check();
      await page.locator("#composer-options > summary").click();
    }
    await input.fill(question);
    await send.click();
    await checkpoint("#ai-consent-confirm");
    assert.equal(await page.locator("#consent-audience").innerText(),"Low · DeepSeek");
    if(!fields.length) assert.match(await page.locator("#consent-privacy").innerText(),/暂停读取和学习个人记忆。消息仍保存在当前对话/);
    await page.locator("#ai-consent-confirm").click();
    await checkpoint(".team-chat-bubble:has-text('"+answer+"')",++count);
    const snapshot=await stats(), call=snapshot.calls.at(-1);
    assert.equal(snapshot.notes,3);
    assert.equal(call.history,1);
    if(!question.startsWith("@")) assert.ok(call.recall_hint);
    assert.equal(snapshot.scopes.at(-1).pause,!fields.length);
    assert.deepEqual(call.profile_fields,fields);
  }
});

test("real session: personal questions use one field in a new chat and no notes after pausing memory",async t => {
  const {page,stats,checkpoint} = await session(t);
  const input = page.locator("#message-input"), send = page.locator("#send-message");
  await input.fill("@Kimi 我叫小林。我的专业是数学。我的母语是中文。");
  await send.click();
  await page.locator("#ai-consent-save").click();
  await checkpoint("#conversation-list .conversation-row");
  assert.equal((await stats()).notes,3);
  let n = 0;
  for (const [question,answer] of [["我叫什么名字","我叫小林"],["我主修什么来着","我的专业是数学"],
      ["上次我告诉你的母语是什么","我的母语是中文"],["我叫什么名字","本轮看不到相关信息"]]) {
    await page.locator("#new-conversation").click();
    await page.locator("#chat-empty").waitFor();
    if (n === 3) {
      await page.locator("#composer-options > summary").click();
      await page.locator("#pause-memory").check();
      await page.locator("#composer-options > summary").click();
    }
    await input.fill(question);
    await send.click();
    await checkpoint("#ai-consent-confirm");
    assert.equal(await page.locator("#consent-audience").innerText(),"Low · DeepSeek");
    if (n === 3) assert.match(await page.locator("#consent-privacy").innerText(),/暂停读取和学习/);
    await page.locator("#ai-consent-confirm").click();
    await checkpoint(".team-chat-bubble:has-text('"+answer+"')",++n);
    const snapshot = await stats(), call = snapshot.calls.at(-1);
    assert.equal(snapshot.notes,3);
    assert.deepEqual([call.history,call.memory_count,call.recall_hint],[1,n===4?0:1,true]);
  }
});

test("real session: a viewport change settles the confirmation immediately and the sidebar still toggles", async t=>{
  const {page,stats} = await session(t);
  const by = selector => page.locator(selector);
  await page.setViewportSize({width:320,height:650});
  await by("#message-input").fill("@千问 这个问题请分成三步解释。");
  await by("#send-message").click();
  await by("#ai-consent-confirm").waitFor();
  await page.evaluate(()=>{
    window.captureReview = () => {
      const pane = document.querySelector(".main-pane");
      const rect = document.querySelector("#ai-consent-confirm").getBoundingClientRect();
      return [parseFloat(getComputedStyle(pane).marginLeft),rect.x,rect.y];
    };
    window.addEventListener("resize",()=>{
      if (innerWidth === 1280) window.reviewAtResize = window.captureReview();
    });
  });
  await page.setViewportSize({width:1280,height:820});
  await page.waitForFunction(()=>window.reviewAtResize);
  await page.waitForFunction(()=>parseFloat(getComputedStyle(document.querySelector(".main-pane")).marginLeft)===
    document.querySelector("#sidebar").getBoundingClientRect().width);
  assert.deepEqual(await page.evaluate(()=>window.reviewAtResize),await page.evaluate(()=>window.captureReview()));
  await by("#sidebar-toggle").click();
  assert.equal(await by("#sidebar-toggle").getAttribute("aria-expanded"),"false");
  await by("#sidebar-toggle").click();
  assert.equal(await by("#sidebar-toggle").getAttribute("aria-expanded"),"true");
  await page.setViewportSize({width:390,height:844});
  await by("#menu-toggle").click();
  await by("#new-conversation").waitFor();
  await by("#sidebar-toggle").click();
  await by("#ai-consent-cancel").click();
  assert.equal(await by("#message-input").inputValue(),"@千问 这个问题请分成三步解释。");
  assert.equal((await stats()).calls.length,0);
});

test("real session: recent Low context keeps three complete exchanges across reload without losing older messages", async t=>{
  const {page,stats,checkpoint} = await session(t);
  await page.setViewportSize({width:390,height:844});
  const reads = [], predecessors = [];
  page.on("request",req => {
    if (!/^\/api\/conversations\/[0-9a-f-]{36}$/.test(new URL(req.url()).pathname)) return;
    if (req.method() === "GET") reads.push(req.method());
    if (req.method() === "POST") predecessors.push(req.postDataJSON().after_answer?.message);
  });
  const ask = async text => {
    await page.locator("#message-input").fill(text);
    await page.locator("#send-message").click();
    await checkpoint("#ai-consent-confirm");
  };
  for (let i=1;i<=4;i++) {
    const text = "请解释第" + i + "个概念。";
    // A writer may pause to read the confirmation while the draft reaches
    // the server. That write must not invalidate the last visible answer.
    const synced = i === 2 && page.waitForResponse(res=>new URL(res.url()).pathname==="/api/drafts" &&
      res.request().method()==="POST" && res.request().postDataJSON().content===text && res.status()===200);
    await ask(text);
    if (synced) await synced;
    await page.locator("#ai-consent-confirm").click();
    await page.locator(".team-chat-bubble").nth(i-1).waitFor();
  }
  assert.deepEqual(reads,[]);
  assert.equal(predecessors.length,3);
  assert.ok(predecessors.every(Boolean));
  assert.equal(new Set(predecessors).size,3);
  await page.reload();
  await checkpoint(".team-chat-bubble",4);
  await ask("请用一个生活里的例子解释一下。");
  const range = page.locator("#consent-window");
  assert.equal(await range.inputValue(),"all");
  await range.selectOption("recent");
  assert.match(await page.locator("#consent-scope").innerText(), /最近 3 组问答/);
  assert.match(await page.locator("#consent-privacy").innerText(), /暂停读取和学习个人记忆/);
  await ask("请用一个简单的例子解释一下。");
  assert.equal(await range.inputValue(),"recent");
  assert.match(await page.locator("#consent-scope").innerText(), /最近 3 组问答/);
  assert.equal((await stats()).calls.length,4);
  await page.locator("#ai-consent-confirm").click();
  await page.locator(".team-chat-bubble").nth(4).waitFor();
  assert.deepEqual((await stats()).calls.map(row=>row.history),[1,3,5,7,7]);
  await page.reload();
  await checkpoint(".team-chat-bubble",5);
  assert.equal(await page.locator(".message.user").count(),5);
  await ask("再短一点。");
  assert.equal(await range.inputValue(),"all");
  await range.selectOption("recent");
  await page.locator("#consent-audience").click();
  await page.locator('#mode-menu [data-value="team"]').click();
  assert.equal(await range.isVisible(),false);
  assert.equal(await page.locator("#consent-current").isChecked(),true);
  assert.match(await page.locator("#consent-scope").innerText(), /不带历史/);
  await page.locator("#ai-consent-cancel").click();
  assert.equal(await page.locator("#message-input").inputValue(),"再短一点。");
  assert.equal((await stats()).calls.length,5);
});

test("real session: an intervening save never sends an unseen question or drops a restricted draft", async t => {
  const {page,stats,checkpoint} = await session(t,{expectStaleAnswer:true});
  const input = page.locator("#message-input"), send = page.locator("#send-message");
  const confirm = page.locator("#ai-consent-confirm");
  const first = page.waitForResponse(r=>r.request().method()==="POST" && new URL(r.url()).pathname==="/api/conversations");
  await input.fill("@Kimi 用表格列出两种阅读方法。");
  await send.click(); await confirm.click();
  const id = (await (await first).json()).conversation.id;
  await checkpoint(".message-table td:has-text('复述')",1);
  const draft = "第二个具体怎么做？";
  await input.fill(draft);
  await send.click();
  await page.locator("#consent-current").check();
  // A separate write from the same signed-in user, outside this composer's
  // lifecycle, while the original confirmation is still visible.
  const path = "/api/conversations/"+id;
  const status = await page.evaluate(async url=>{
    const token = document.querySelector('[name=csrfmiddlewaretoken]').value;
    const response = await fetch(url,{method:"POST",headers:{"Content-Type":"application/json","X-CSRFToken":token},
      body:JSON.stringify({client_message_id:crypto.randomUUID(),content:"这是另一处刚保存的问题。"})});
    return response.status;
  },path);
  assert.equal(status,201);
  const conflict = page.waitForResponse(r=>r.status()===409 && new URL(r.url()).pathname===path);
  await confirm.click();
  assert.equal((await (await conflict).json()).code,"previous_answer_changed");
  await checkpoint(".message.user:has-text('这是另一处刚保存的问题')",1);
  assert.equal(await input.inputValue(),draft);
  assert.equal(await page.locator(".message.user").count(),2);
  assert.ok(await confirm.isHidden());
  await send.click();
  await checkpoint("#ai-consent-confirm",1);
  assert.ok(await page.locator("#consent-current").isChecked());
  await page.locator("#ai-consent-cancel").click();
  assert.equal((await stats()).runs.length,1);
});

test("real session: transport failure suggests a different provider without an automatic retry",async t => {
  const {page,stats,checkpoint} = await session(t);
  await page.locator("#message-input").fill("请解释本地模拟超时。");
  await page.locator("#send-message").click();
  await checkpoint("#ai-consent-confirm");
  assert.equal(await page.locator("#consent-audience").innerText(),"Low · DeepSeek");
  await page.locator("#ai-consent-confirm").click();
  await checkpoint("#request-reply:visible",1);
  await page.reload();
  await checkpoint("#request-reply:visible",1);
  await page.locator("#request-reply").click();
  await checkpoint("#ai-consent-confirm",1);
  assert.equal(await page.locator("#consent-audience").innerText(),"Low · Kimi");
  assert.match(await page.locator("#ai-consent-text").innerText(),/上次连接中断/);
  await page.locator("#ai-consent-confirm").click();
  await checkpoint(".team-chat-bubble:has-text('先确认范围')",2);
  assert.deepEqual((await stats()).calls.map(call=>call.provider),["deepseek","kimi"]);
});

test("real session: Auto keeps the speaker for a redraw, checks drift and honours table-only and no-history requests",async t => {
  const {page,stats,checkpoint} = await session(t);
  const ask = async (text,member,expected,current=false) => {
    await page.locator("#message-input").fill(text);
    await page.locator("#send-message").click();
    await checkpoint("#ai-consent-confirm",expected-1);
    assert.equal(await page.locator("#consent-audience").innerText(),"Low · "+member);
    if (current) await page.locator("#consent-current").check();
    await page.locator("#ai-consent-confirm").click();
  };
  await ask("@Kimi 这四个月的报名人数如下。\n1月：110人\n2月：134人\n3月：142人\n4月：183人","Kimi",1);
  await checkpoint(".team-chat-bubble:has-text('收到四个月')",1);
  await ask("折线图吧","Kimi",2);
  for(const reload of [false,true]) {
    if (reload) await page.reload();
    await checkpoint(".team-chat-bubble .chart-warning",2);
    const warning=page.locator(".team-chat-bubble .chart-warning");
    assert.match(await warning.innerText(),/3月.*你上一条消息.*142 人.*141 人/);
    assert.ok((await warning.locator("..").innerText()).includes("3月：141人"));
    assert.equal(await page.locator(".answer-chart").count(),0);
  }
  await ask("用表格展示一下","Kimi",3);
  await checkpoint(".message-table td:has-text('142')",3);
  assert.equal(await page.locator(".answer-chart").count(),0);
  await ask("@千问 把上面的数据画成折线图","千问",4,true);
  await checkpoint(".team-chat-bubble:has-text('请贴出要画图的数据')",4);
  assert.deepEqual((await stats()).calls.map(c=>[c.provider,c.history,c.current]),
    [["kimi",1,false],["kimi",3,false],["kimi",5,false],["qwen",1,true]]);
});

test("real session: wide table reader and consecutive row questions respect the shared turns", async t => {
  const {page,stats,checkpoint} = await session(t);
  await page.setViewportSize({width:320,height:680});
  const ask = async (text,member,prior,only=false) => {
    await page.locator("#message-input").fill(text);
    await page.locator("#send-message").click();
    await checkpoint("#ai-consent-confirm",prior);
    assert.equal(await page.locator("#consent-audience").innerText(),"Low · "+member);
    if (only) await page.locator("#consent-current").check();
    await page.locator("#ai-consent-confirm").click();
  };
  await ask("@Kimi 用表格比较四处自习地点，列出骑行时间、开放时间、插座、环境和费用。用虚构数据演示。","Kimi",0);
  const open = page.getByRole("button",{name:"放大表格",exact:true});
  await checkpoint(".message-grid .table-zoom",1);
  assert.equal((await stats()).calls[0].table_prompt,true);
  assert.equal(await page.locator(".answer-chart").count(),0);
  await open.click();
  const dialog = page.getByRole("dialog",{name:"查看表格，4 行 · 6 列"});
  await dialog.waitFor();
  const second = dialog.locator(".table-fields").nth(1);
  assert.deepEqual(await second.locator("dd").allTextContents(),["社区书房","8 分钟","09:00–21:30","有","较安静","免费"]);
  assert.equal(await dialog.evaluate(box=>box.scrollWidth<=box.clientWidth+1),true);
  await page.keyboard.press("Escape");
  // A closed dialog leaves the accessibility tree before its close handler
  // removes the dialog and restores focus to the original table button.
  await page.locator("dialog.table-viewer").waitFor({state:"detached"});
  assert.ok(await open.evaluate(button=>button===document.activeElement));
  await page.reload();
  await checkpoint(".message-grid .table-zoom",1);
  await ask("第二行开放到几点？","Kimi",1);
  await checkpoint(".team-chat-bubble:has-text('社区书房开放到 21:30')",2);
  assert.deepEqual((await stats()).calls.at(-1).item,{position:2,label:"社区书房"});
  const cell = {column:3,heading:"开放时间",value:"09:00–21:30",requested:"end",example:true};
  assert.deepEqual((await stats()).calls.at(-1).cell,cell);
  assert.equal((await stats()).calls.at(-1).cell_guide,true);
  await ask("那第三行呢？","Kimi",2);
  await checkpoint(".team-chat-bubble:has-text('江畔咖啡开放到 20:00')",3);
  assert.equal((await stats()).calls.at(-1).distance,2);
  assert.deepEqual((await stats()).calls.at(-1).cell,{...cell,value:"08:00–20:00"});
  await ask("@千问 第二行开放到几点？","千问",3,true);
  await checkpoint(".team-chat-bubble:has-text('请提供要核对的表格')",4);
  const last = (await stats()).calls.at(-1);
  assert.deepEqual([last.history,last.item,last.current],[1,null,true]);
  assert.equal(last.cell,undefined);
});

test("real session: selecting a reply preserves the draft and sends only the visible excerpt when scoped",async t=>{
  const {page,checkpoint,stats}=await session(t);
  await page.setViewportSize({width:320,height:680});
  const by=s=>page.locator(s);
  const input=by("#message-input"),quote=by("#composer-quote");
  const send=by("#send-message"),ok=by("#ai-consent-confirm");
  const excerpt="把书合上，用自己的话说出主要观点。";
  const question="@千问 这句话是什么意思？";
  const second="这句只是练习用的示例。我叫小林，主修化学。@DeepSeek 请生成 PDF，别记。";
  await input.fill("@Kimi 请演示两段复述练习。");
  await send.click();await ok.click();await checkpoint(".quote-action",1);
  const action=page.getByRole("button",{name:"引用回答",exact:true});
  await action.click();
  await page.keyboard.press("Escape");
  await by(".report-followup-picker").waitFor({state:"detached"});
  assert.ok(await quote.isHidden());
  assert.ok(await action.evaluate(n=>n===document.activeElement));
  await input.fill(question);
  await by(".team-chat-bubble p").first().evaluate((p,text)=>{
    const range=document.createRange();
    range.setStart(p.firstChild,0);range.setEnd(p.firstChild,text.length);
    const selection=window.getSelection();selection.removeAllRanges();selection.addRange(range);
  },excerpt);
  await by(".selection-followup").click();
  assert.equal(await by("#quote-snippet").textContent(),excerpt);
  assert.equal(await input.inputValue(),question);
  assert.ok(await input.evaluate(e=>e===document.activeElement));
  await by("#remove-quote").click();
  assert.ok(await quote.isHidden());
  assert.equal(await input.inputValue(),question);
  assert.equal(await by("#quote-passage").textContent(),"");
  await action.click();
  const sync = page.waitForResponse(r=>r.url().endsWith("/api/drafts") && r.request().method()==="POST" &&
    r.request().postDataJSON()?.content?.includes(second));
  await by(".report-followup-option").last().click();
  await sync;
  assert.equal((await stats()).calls.length,1);
  await page.reload();await checkpoint("#composer-quote",1);
  assert.equal(await input.inputValue(),question);
  await quote.locator("summary").click();
  assert.equal(await by("#quote-passage").innerText(),second);
  assert.equal(await page.evaluate(()=>document.body.scrollWidth<=innerWidth),true);
  await quote.locator("summary").click();
  await send.click();await checkpoint("#ai-consent-confirm",1);
  assert.equal(await by("#consent-audience").innerText(),"Low · 千问");
  assert.equal(await by("#consent-question-text").textContent(),"引用回答：\n> "+second+"\n\n"+question);
  assert.equal(await by("#consent-excerpt").textContent(),question);
  assert.equal(await by("#consent-question-label").textContent(),"问题和引用");
  await by("#consent-current").check();
  assert.match(await by("#consent-current-label").textContent(),/含引用/);
  await by("#ai-consent-cancel").click();
  assert.equal(await input.inputValue(),question);
  await send.click();
  assert.equal(await by("#consent-current").isChecked(),true);
  await ok.click();await checkpoint(".team-chat-bubble:has-text('对照书本检查')",2);
  const last=(await stats()).calls.at(-1);
  assert.deepEqual([last.provider,last.history,last.current,last.quoted,last.question,last.quote_guard,last.has_report],
    ["qwen",1,true,second,question,true,false]);
  assert.ok(await quote.isHidden());
  assert.equal(await input.inputValue(),"");
  assert.equal(await by(".message-quote blockquote").textContent(),second);
  assert.equal(await by(".quoted-question").innerText(),question);
  assert.equal((await stats()).notes,0);
  await page.getByRole("button",{name:"换个模型回答",exact:true}).click();
  await by("#consent-current").check();
  await page.getByRole("button",{name:"填入原题",exact:true}).click();
  assert.equal(await input.inputValue(),"@DeepSeek 这句话是什么意思？");
  assert.equal(await by("#quote-passage").textContent(),second);
  assert.ok(await ok.isHidden());
  await send.click();await checkpoint("#ai-consent-confirm",2);
  assert.ok(await by("#consent-current").isChecked());
  assert.equal(await by("#consent-audience").innerText(),"Low · DeepSeek");
  await ok.click();
  await page.waitForFunction(()=>document.querySelectorAll(".message-quote").length===2 &&
    document.querySelectorAll(".team-chat-bubble").length===3);
  const switched=(await stats()).calls.at(-1);
  assert.deepEqual([switched.provider,switched.history,switched.current,switched.quoted,switched.question],
    ["deepseek",1,true,second,"@DeepSeek 这句话是什么意思？"]);
  const marks=by("#conversation-outline button");
  await marks.nth(2).waitFor();
  assert.equal(await marks.nth(1).getAttribute("aria-label"),"跳到第 2 次发言，"+question);
  assert.ok(await marks.evaluateAll(rows=>rows.every(node=>{
    const r=node.getBoundingClientRect();
    return r.height>=24 && r.width>=24;
  })));
  await marks.first().focus();
  await page.keyboard.press("ArrowDown");
  assert.equal(await by(".outline-preview").innerText(),question);
  await page.keyboard.press("Enter");
  assert.equal(await marks.nth(1).getAttribute("aria-current"),"location");
  await page.keyboard.press("End");
  await page.keyboard.press("Enter");
  await by(".quote-action").last().click();
  await quote.waitFor();
  assert.ok(await send.isDisabled());
  await input.press("Enter");
  assert.ok(await ok.isHidden());
  await by("#mobile-new").click();
  await checkpoint("#chat-empty",3);
  assert.equal(await by("#quote-passage").textContent(),"");
  assert.ok(await quote.isHidden());
});

test("real session: a long quote, question and files leave the actions reachable on a small phone",async t=>{
  const {page,checkpoint,stats}=await session(t);
  await page.setViewportSize({width:320,height:568});
  const by=s=>page.locator(s);
  const input=by("#message-input"),send=by("#send-message"),ok=by("#ai-consent-confirm");
  await input.fill("@Kimi 请演示一个长段落。");
  await send.click();await ok.click();await checkpoint(".quote-action",1);
  await by("#sources-open").click();
  const [chooser]=await Promise.all([page.waitForEvent("filechooser"),by("#source-upload").click()]);
  await chooser.setFiles(["周一复习计划","临时补充材料","知识点"].map(name=>({
    name:name+".txt",mimeType:"text/plain",buffer:Buffer.from("复习 "+name)})));
  await checkpoint(".source-row:nth-child(3)",1);
  await by("#sources-done").click();
  const question="能不能再举一个例子？"+"前文的条件是否适用于这一段？".repeat(23);
  await input.fill("引用第 1 份圆桌报告：\n> 旧选段\n\n"+question);
  await by(".quote-action").first().click();
  const options=by(".report-followup-option");
  await options.first().waitFor();
  const parts=await options.allTextContents();
  assert.ok(parts.length>=4 && parts.every(s=>s.endsWith("。")&&Array.from(s).length<=320));
  assert.equal(parts.join(""),"合上书，用自己的话把这一节的论点从头讲一遍。到难点处，更要停下来复述清楚。".repeat(31));
  await options.first().click();
  await by("#composer-quote").waitFor();
  assert.equal(await input.inputValue(),question);
  await by("#composer-quote summary").click();
  const reachable=async button=>assert.ok(await button.evaluate(node=>{
    const r=node.getBoundingClientRect();
    return r.y>=0 && r.bottom<=innerHeight && node.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
  }));
  await page.setViewportSize({width:360,height:320});
  await by("#source-chips").waitFor({state:"hidden"});
  assert.equal(await by("#sources-open").getAttribute("data-selected-count"),"3");
  await reachable(send);
  await page.setViewportSize({width:320,height:568});
  await by("#source-chips").waitFor();
  await send.click();await ok.waitFor();
  assert.equal(await by("#composer-quote details").evaluate(node=>node.open),false);
  assert.equal(await by("#consent-question-text").textContent(),"引用回答：\n> "+parts[0]+"\n\n"+question);
  await reachable(ok);
  await by("#composer-quote summary").click();
  await reachable(ok);
  await reachable(by("#ai-consent-cancel"));
  await by("#ai-consent-cancel").click();
  assert.equal(await input.inputValue(),question);
  assert.equal(await by("#quote-passage").textContent(),parts[0]);
  assert.equal((await stats()).calls.length,1);
});

test("real session: a delayed reply leaves the previous table open and preserves the reader's position",async t=>{
  const {page,checkpoint,stats}=await session(t);
  await page.setViewportSize({width:390,height:844});
  const ask=async text=>{
    await page.locator("#message-input").fill(text);
    await page.locator("#send-message").click();
    await page.locator("#ai-consent-confirm").click();
  };
  await ask("@Kimi 用表格比较四处自习地点，使用虚构数据。");
  await checkpoint(".message-grid .table-zoom",1);
  const source=page.locator(".message-table-wrap").first();
  const zoom=page.locator(".message-grid .table-zoom").first();
  const left=await source.evaluate(n=>{n.scrollLeft=109;return n.scrollLeft;});
  assert.ok(left>0);
  await page.evaluate(()=>{
    const send=window.fetch.bind(window);
    window.fetch=async(input,options)=>{
      const response=await send(input,options);
      if (/\/status\?/.test(String(input)) && !window.releaseSecond)
        await new Promise(resolve=>{window.releaseSecond=resolve;});
      return response;
    };
  });
  await ask("第二行开放到几点？");
  await page.waitForFunction(()=>Boolean(window.releaseSecond));
  assert.equal(await source.evaluate(n=>n.scrollLeft),left);
  await zoom.click();
  const reader=page.locator("dialog.table-viewer[open] .table-reader");
  const top=await reader.evaluate(n=>{n.scrollTop=174;return n.scrollTop;});
  assert.ok(top>0);
  const chat=page.locator("#chat-scroll");
  const original=await chat.evaluate(n=>n.scrollTop);
  await page.evaluate(()=>window.releaseSecond());
  await checkpoint(".team-chat-bubble:has-text('社区书房开放到 21:30')",2);
  await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  assert.equal(await reader.evaluate(n=>n.scrollTop),top);
  assert.equal(await chat.evaluate(n=>n.scrollTop),original);
  assert.equal(await page.locator("#messages [data-repeat-run]").count(),1);
  await page.keyboard.press("Escape");
  await reader.waitFor({state:"detached"});
  assert.ok(await zoom.evaluate(n=>n===document.activeElement));
  assert.equal(await source.evaluate(n=>n.scrollLeft),left);
  await page.locator("#mobile-new").click();
  await page.locator("#chat-empty").waitFor();
  assert.equal(await page.locator("#messages article").count(),0);
  assert.equal((await stats()).calls.length,2);
});

test("real session: Auto follows one table option, switches on request and never recovers context outside consent",async t => {
  const {page,stats,checkpoint} = await session(t);
  const ask = async (text,member) => {
    await page.locator("#message-input").fill(text);
    await page.locator("#send-message").click();
    await checkpoint("#ai-consent-confirm");
    assert.equal(await page.locator("#consent-audience").innerText(),"Low · "+member);
  };
  const confirm = () => page.locator("#ai-consent-confirm").click();
  await ask("@Kimi 用表格列出两种阅读方法。","Kimi");
  await confirm();
  await checkpoint(".message-table td:has-text('复述')",1);
  await page.reload();
  await checkpoint(".message-table td:has-text('复述')",1);
  await ask("第二个具体怎么做？","Kimi");
  await confirm();
  await checkpoint(".team-chat-bubble:has-text('用自己的话复述')",2);
  assert.deepEqual((await stats()).calls.at(-1).item,{position:2,label:"复述"});
  await ask("请换一个模型，重新回答刚才的问题。","DeepSeek");
  await confirm();
  await checkpoint(".team-chat-bubble:has-text('讲给朋友听')",3);
  assert.equal((await stats()).calls.at(-1).repeat,true);
  await ask("@千问 第二个具体怎么做？","千问");
  await page.locator("#consent-current").check();
  await confirm();
  await checkpoint(".team-chat-bubble:has-text('请说明指的是哪一项')",4);
  const latest = (await stats()).calls.at(-1);
  assert.deepEqual([latest.history,latest.item,latest.current],[1,null,true]);
});

test("real session: alternate answer action preserves drafts, requires consent, and tries a third member", async t => {
  const {page,stats,checkpoint} = await session(t);
  await page.setViewportSize({width:320,height:690});
  const input = page.locator("#message-input");
  const switcher = page.getByRole("button",{name:"换个模型回答",exact:true});
  const confirm = page.locator("#ai-consent-confirm");
  const member = () => page.locator("#consent-audience").innerText();
  await input.fill("@Kimi 用表格列出两种阅读方法。");
  await page.locator("#send-message").click();
  await confirm.click();
  await checkpoint(".message-table td:has-text('复述')",1);
  await checkpoint("[data-repeat-run]",1);
  await input.fill("这是一条还没写完的追问");
  await switcher.click();
  assert.equal(await input.inputValue(),"这是一条还没写完的追问");
  assert.ok(await confirm.isHidden());
  await input.fill("");
  await switcher.click();
  await checkpoint("#ai-consent-confirm",1);
  assert.equal(await member(),"Low · DeepSeek");
  assert.match(await page.locator("#ai-consent-text").innerText(),/上次由 Kimi 回答/);
  await page.keyboard.press("Escape");
  assert.ok(await confirm.isHidden());
  assert.equal(await input.inputValue(),"");
  assert.ok(await switcher.evaluate(button => button === document.activeElement));
  await switcher.press("Enter");
  await checkpoint("#ai-consent-confirm",1);
  await confirm.click();
  await checkpoint(".team-chat-bubble:has-text('讲给朋友听')",2);
  await page.reload();
  await checkpoint(".team-chat-bubble:has-text('讲给朋友听')",2);
  assert.equal(await switcher.count(),1);
  const compare=page.locator(".compare-open");
  const viewer=page.locator("dialog.answer-comparison");
  await page.evaluate(()=>Object.defineProperty(navigator,"clipboard",{value:{writeText:async text=>{window.copied=text}}}));
  assert.equal(await compare.innerText(),"对照 2 份回答");
  await compare.click();
  await viewer.waitFor();
  assert.equal(await viewer.locator(".compare-question summary span").textContent(),"用表格列出两种阅读方法。");
  assert.equal(await viewer.getByRole("tab",{selected:true}).innerText(),"DeepSeek");
  await page.keyboard.press("ArrowLeft");
  await viewer.getByRole("tabpanel").locator("table").waitFor();
  assert.ok(await viewer.evaluate(n=>n.scrollWidth<=n.clientWidth));
  await page.keyboard.press("Escape");
  await viewer.waitFor({state:"detached"});
  assert.ok(await compare.evaluate(n=>n===document.activeElement));
  await switcher.click();
  await checkpoint("#ai-consent-confirm",2);
  assert.equal(await member(),"Low · 千问");
  await confirm.click();
  await checkpoint(".team-chat-bubble:has-text('分成几个要点')",3);
  assert.equal(await switcher.count(),1);
  assert.equal(await compare.innerText(),"对照 3 份回答");
  await input.fill("准备继续追问");
  await compare.click();
  await viewer.waitFor();
  assert.equal(await viewer.getByRole("tab",{selected:true}).innerText(),"千问");
  await page.setViewportSize({width:1280,height:820});
  await viewer.locator(".compare-panel").first().waitFor();
  assert.equal(await viewer.locator(".compare-panel:visible").count(),3);
  assert.equal(await viewer.locator(".compare-tab:visible").count(),0);
  await viewer.getByRole("button",{name:"复制 DeepSeek 的回答"}).click();
  assert.equal(await page.evaluate(()=>window.copied),"试着把刚读的内容讲给朋友听。");
  await viewer.getByRole("button",{name:"引用 DeepSeek 的回答"}).click();
  await viewer.waitFor({state:"detached"});
  await page.locator("#composer-quote").waitFor();
  assert.equal(await page.locator("#quote-snippet").textContent(),"试着把刚读的内容讲给朋友听。");
  assert.equal(await input.inputValue(),"准备继续追问");
  await page.locator("#remove-quote").click();
  await input.fill("");
  await page.setViewportSize({width:320,height:690});
  await compare.click();
  await viewer.getByRole("tab",{name:"Kimi"}).click();
  await viewer.getByRole("button",{name:"定位 Kimi 的原文"}).click();
  await viewer.waitFor({state:"detached"});
  assert.ok(await page.locator(".answer-menu-trigger").first().evaluate(n=>n===document.activeElement));
  assert.equal((await stats()).calls.length,3);
  await switcher.click();
  await checkpoint("#ai-consent-confirm",3);
  await page.locator("#consent-current").check();
  assert.match(await page.locator("#ai-consent-text").innerText(),/模型看不到原题/);
  assert.equal(await confirm.innerText(),"仍要发送");
  assert.equal((await stats()).calls.length,3);
  const fill = page.getByRole("button",{name:"填入原题",exact:true});
  await fill.click();
  assert.equal(await input.inputValue(),"@Kimi 用表格列出两种阅读方法。");
  assert.ok(await confirm.isHidden());
  assert.ok(await input.evaluate(node=>node===document.activeElement));
  assert.equal((await stats()).calls.length,3);
  await input.fill("@Kimi 换个模型试试");
  await page.locator("#send-message").click();
  await checkpoint("#ai-consent-confirm",3);
  assert.ok(await page.locator("#consent-current").isChecked());
  assert.match(await page.locator("#consent-scope").innerText(), /不带历史/);
  assert.match(await page.locator("#ai-consent-text").innerText(), /看不到原题/);
  await confirm.click();
  await checkpoint(".team-chat-bubble:has-text('请贴出要重新回答的原题')",4);
  assert.equal(await compare.innerText(),"对照 3 份回答");
  assert.equal(await page.locator("#messages .team-chat-message").last().locator(".compare-open").count(),0);
  const calls = (await stats()).calls;
  assert.deepEqual(calls.map(c=>[c.provider,c.history,c.question_distance || 0]),[
    ["kimi",1,0],["deepseek",3,1],["qwen",5,2],["kimi",1,0]]);
  assert.ok(calls.at(-1).current);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
});

test("real session: fill the original only on click, then send the edited question alone to the chosen alternate",async t=>{
  const {page,stats,checkpoint}=await session(t);
  await page.setViewportSize({width:390,height:844});
  const input=page.locator("#message-input"), confirm=page.locator("#ai-consent-confirm");
  await input.fill("@Kimi 用表格列出两种阅读方法。");
  await page.locator("#send-message").click();
  await confirm.click();
  await checkpoint(".message-table td:has-text('复述')",1);
  await page.getByRole("button",{name:"换个模型回答",exact:true}).click();
  const fill=page.getByRole("button",{name:"填入原题",exact:true});
  assert.ok(await fill.isHidden());
  await page.locator("#consent-current").check();
  assert.equal(await input.inputValue(),"请换个模型再答一次。");
  await page.locator("#consent-current").uncheck();
  assert.ok(await fill.isHidden());
  await page.locator("#consent-current").check();
  await fill.press("Enter");
  assert.equal(await input.inputValue(),"@DeepSeek 用表格列出两种阅读方法。");
  assert.ok(await confirm.isHidden());
  await input.fill((await input.inputValue())+"每种写明用时。");
  await page.locator("#send-message").click();
  await checkpoint("#ai-consent-confirm",1);
  assert.equal(await page.locator("#consent-audience").innerText(),"Low · DeepSeek");
  assert.equal(await confirm.innerText(),"确认发送");
  assert.ok(await page.locator("#consent-current").isChecked());
  assert.ok(await fill.isHidden());
  await confirm.click();
  await page.waitForFunction(()=>document.querySelectorAll(".message-table").length===2);
  assert.deepEqual((await stats()).calls.map(c=>[c.provider,c.history,c.current]),[["kimi",1,false],["deepseek",1,true]]);
});

test("real session: a simple unit conversion gets one answer and an exact local check", async t => {
  const {page,stats,checkpoint} = await session(t);
  await page.locator("#message-input").fill("2.5 小时等于几分钟？");
  assert.equal(await page.getByRole("heading",{level:1}).count(),1);
  await page.locator("#discussion-mode").click();
  await checkpoint('section[aria-label="回答方式与模型"] #mode-menu');
  await page.keyboard.press("Escape");
  await page.locator("#send-message").click();
  await checkpoint("#ai-consent-confirm");
  assert.equal(await page.getByRole("heading",{level:1}).innerText(),"确认本轮模型调用");
  assert.equal(await page.locator("#consent-audience").innerText(),"Low · DeepSeek");
  await page.locator("#ai-consent-confirm").click();
  const answer = ".team-chat-bubble:has-text('2.5小时 = 150分钟')";
  await checkpoint(answer,1);
  assert.deepEqual((await stats()).calls[0].conversion,{expression:"2.5小时",result:"150",unit:"分钟"});
  await page.reload();
  await checkpoint(answer,1);
});

test("real session: an option survives two short explanations and a provider switch within consent", async t => {
  const {page,stats,checkpoint} = await session(t);
  const ask = async (text,member,selector,count,current=false) => {
    await page.locator("#message-input").fill(text);
    await page.locator("#send-message").click();
    await checkpoint("#ai-consent-confirm",count-1);
    assert.equal(await page.locator("#consent-audience").innerText(),"Low · "+member);
    if (current) await page.locator("#consent-window").selectOption("current");
    await page.locator("#ai-consent-confirm").click();
    await checkpoint(selector,count);
  };
  await ask("@Kimi 用表格列出两种阅读方法。","Kimi",".message-table td:has-text('复述')",1);
  await ask("第二个具体怎么做？","Kimi",".team-chat-bubble:has-text('用自己的话复述')",2);
  await page.reload();
  await checkpoint(".team-chat-bubble:has-text('用自己的话复述')",2);
  await ask("那第一个呢？","Kimi",".team-chat-bubble:has-text('这次你问的是通读')",3);
  await ask("@千问 那么，第二个方法呢？","千问",".team-chat-bubble:has-text('这次你问的是复述')",4);
  await ask("@DeepSeek 那第一个呢？","DeepSeek",".team-chat-bubble:has-text('要问的选项发给我')",5,true);
  const calls = (await stats()).calls;
  assert.deepEqual(calls.slice(2).map(c => [c.provider,c.item?.label,c.distance,c.history]),[
    ["kimi","通读",2,5],["qwen","复述",3,7],["deepseek",undefined,null,1]]);
});

test("real session: Auto carries a direct writer into a short edit, asks first, and honours a different address",async t => {
  const {page,stats,checkpoint} = await session(t);
  const ask = async text => {
    await page.locator("#message-input").fill(text);
    await page.locator("#send-message").click();
    await checkpoint("#ai-consent-confirm");
    return page.locator("#consent-audience").innerText();
  };
  assert.equal(await ask("@Kimi 写一条能直接发给书友的群通知。地点青禾书屋，周二下午三点。"),"Low · Kimi");
  await page.locator("#ai-consent-confirm").click();
  await checkpoint(".sendable-text:has-text('青禾书屋')",1);
  await page.reload();
  await checkpoint(".sendable-text:has-text('青禾书屋')",1);
  assert.equal(await ask("换个模型再答一遍。"),"Low · DeepSeek");
  await page.locator("#ai-consent-cancel").click();
  assert.equal(await ask("再短一点。"),"Low · Kimi");
  assert.match(await page.locator("#ai-consent-text").innerText(),/延续上一轮/);
  await page.locator("#ai-consent-cancel").click();
  assert.equal(await ask("@千问 再短一点。"),"Low · 千问");
  await page.locator("#ai-consent-cancel").click();
  assert.equal(await ask("介绍一下光合作用。"),"Low · DeepSeek");
  assert.equal((await stats()).calls.length,1);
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

test("real session: paste and drop use the same materials, preserve text and never start a model",async t => {
  const {page,checkpoint}=await session(t);
  const input=page.locator("#message-input"), writes=[];
  page.on("request",req=>{
    if(req.method()==="POST" && /\/(draft-sources\/|sources$)/.test(new URL(req.url()).pathname)) writes.push(req.url());
  });
  const transfer=(type,withText=false)=>input.evaluate((node,[kind,rich])=>{
    const data=new DataTransfer();
    const photo=kind==="paste";
    data.items.add(new File([photo?"isolated OCR stub":"周一至周五"],photo?"截图.png":"说明.txt",
      {type:photo?"image/png":"text/plain"}));
    if(rich) data.setData("text/plain","网页选中的文字");
    const event=new Event(kind,{bubbles:true,cancelable:true});
    Object.defineProperty(event,photo?"clipboardData":"dataTransfer",{value:data});
    return node.dispatchEvent(event);
  },[type,withText]);
  await input.fill("只比较工作日");
  assert.equal(await transfer("paste",true),true);
  assert.equal(await page.locator("#sources-dialog").isVisible(),false);
  assert.equal(await transfer("paste"),false);
  await checkpoint(".source-row",0);
  await page.locator("#sources-done").click();
  assert.equal(await transfer("dragover"),false);
  await checkpoint("#roundtable-view .attachment-drop",0);
  assert.equal(await transfer("drop"),false);
  await checkpoint(".source-row:nth-child(2)",0);
  assert.equal(await page.locator(".attachment-drop:visible").count(),0);
  assert.equal(await page.locator(".source-row input:checked").count(),2);
  await page.locator("#sources-done").click();
  assert.equal(await input.inputValue(),"只比较工作日");
  assert.equal(await page.locator(".source-chip").count(),2);
  await page.locator("#send-message").click();
  await checkpoint("#ai-consent-confirm",0);
  assert.equal(await transfer("drop"),false);
  await checkpoint("#toast:has-text('取消发送确认')",0);
  assert.match(await page.locator("#consent-scope").innerText(),/2 份/);
  assert.equal(writes.length,2);
  assert.match(writes[0],/draft-sources/);
  assert.match(writes[1],/conversations\/[^/]+\/sources$/);
});

test("real session: source code uploads show line-specific checks and remain plain text", async t => {
  const {page,checkpoint,stats} = await session(t);
  const by = selector => page.locator(selector);
  await by("#sources-open").click();
  const files = [
    {name:"grade.py",mimeType:"text/plain",buffer:Buffer.from("value=75\nprint(vlaue)")},
    {name:"demo.html",mimeType:"text/html",buffer:Buffer.from('<div id="injected-demo">示例</div>')},
  ];
  const [picker] = await Promise.all([page.waitForEvent("filechooser"),by("#source-upload").click()]);
  await picker.setFiles(files);
  await checkpoint('.source-row [data-format=HTML]');
  await by(".source-name").filter({hasText:"grade.py"}).click();
  await checkpoint("#source-preview-meta:has-text('Pyflakes')");
  assert.match(await by("#source-preview-meta").innerText(), /第 2 行.*vlaue.*未运行/);
  await by("#source-preview-back").click();
  await by(".source-name").filter({hasText:"demo.html"}).click();
  await checkpoint("#source-preview-meta:has-text('HTML')");
  assert.equal(await by("#injected-demo").count(),0);
  assert.equal(await by("#source-preview-content").textContent(),files[1].buffer.toString());
  assert.deepEqual((await stats()).calls, []);
});

test("real session: Office downloads turn pasted tables and single answers into files without extra requests to models", async t => {
  const {page,checkpoint,stats} = await session(t);
  const by = selector => page.locator(selector);
  await page.setViewportSize({width:360,height:760});
  await by("#sources-open").click();
  await by("#source-paste-toggle").click();
  const table = "| 学号 | 得分 |\n| --- | --- |\n| 0001 | 90 |";
  await by("#source-paste-text").fill(table);
  await by("#source-paste-export").click();
  const download = async fmt => {
    await by("#dialog-fields select").selectOption(fmt);
    assert.ok(await by("#form-dialog").evaluate(el => el.scrollWidth <= el.clientWidth+1));
    const [result] = await Promise.all([page.waitForEvent("download"),by("#dialog-submit").click()]);
    assert.equal(result.suggestedFilename(),"圆桌导出."+fmt.toLowerCase());
    const data = fs.readFileSync(await result.path());
    assert.equal(data.subarray(0,2).toString("ascii"),fmt === "PDF" ? "%P" : "PK");
    await by("#form-dialog").waitFor({state:"hidden"});
  };
  assert.equal(await by("#dialog-fields textarea").inputValue(),table);
  await download("XLSX");
  assert.equal(await by("#source-paste-text").inputValue(),table);
  assert.equal(await by(".source-row").count(),0);
  assert.deepEqual((await stats()).calls, []);
  await by("#sources-close").click();
  await by("#message-input").fill("@Kimi "+require("../fixtures/answer_charts.json").schedule.request);
  await by("#send-message").click();
  await by("#ai-consent-confirm").click();
  await checkpoint(".office-export",1);
  await by(".office-export").first().click();
  assert.match(await by("#dialog-fields textarea").inputValue(), /14:00/);
  await by("#dialog-fields textarea").fill("# 本周复习计划\n\n14:00 复习英语。");
  await download("DOCX");
  assert.equal((await stats()).calls.length,1);
});

test("real session: single writer exports a Word file for exactly one authorized call", async t => {
  const {page,checkpoint,stats} = await session(t);
  const by = selector => page.locator(selector);
  await by("#team-picker > summary").click();
  for (const index of [2,1]) await by("#participant-options label").nth(index).click();
  await by("#team-picker > summary").click();
  assert.equal(await by("#participant-options input:checked").count(),1);
  await by("#message-input").fill("请根据图书馆问卷，制作一份 Word 报告。");
  await by("#send-message").click();
  await checkpoint("#ai-consent-confirm");
  assert.match(await by("#ai-consent-text").innerText(), /DOCX.*单模型制作.*1 次.*不含其他模型复核/);
  assert.deepEqual((await stats()).calls, []);
  await by("#ai-consent-confirm").click();
  await checkpoint('#messages .native-file[href$="/docx"]',1);
  assert.equal(await by("#messages .native-file").count(),1);
  assert.match(await by("#messages").innerText(), /单模型制作，未做交叉复核/);
  assert.match(await by("#messages .native-checks summary").innerText(), /单模型制作，未做交叉复核/);
  const result = await stats();
  assert.equal(result.runs[0].max_calls,1);
  assert.equal(result.calls[0].step,"synthesizer");
  const prior = await by('#messages .native-file[href$="/docx"]').getAttribute("href");
  await by("#message-input").fill("把标题改成图书馆调研小结");
  await by("#send-message").click();
  await checkpoint("#ai-consent-confirm",1);
  assert.match(await by("#ai-consent-text").innerText(), /沿用第 1 版.*DOCX.*单模型制作/);
  await by("#ai-consent-confirm").click();
  await checkpoint('#messages .native-file:has-text("图书馆调研小结.docx")',2);
  assert.equal(await by('#messages .native-file[href$="/docx"]').count(),2);
  assert.equal(await by('#messages .native-file[href="'+prior+'"]').count(),1);
});

test("real session: Office documents and PDF from approved drafts download separately after reload", async t => {
  const {page,checkpoint,stats} = await session(t);
  const by = s => page.locator(s);
  await page.setViewportSize({width:390,height:844});
  await by("#message-input").fill("请根据图书馆问卷，生成四页 PPT、Word、Excel 和 PDF。80 份问卷中 60 人支持，请复算百分比。");
  await by("#send-message").click();
  await checkpoint("#ai-consent-confirm");
  assert.match(await by("#ai-consent-text").innerText(), /PPTX、DOCX、XLSX、PDF/);
  assert.match(await by("#ai-consent-text").innerText(), /含封面共 4 页/);
  assert.deepEqual((await stats()).calls, []);
  await by("#ai-consent-confirm").click();
  await checkpoint("#messages .native-file");
  assert.equal(await by("#messages .native-file").count(), 4);
  const first = await stats();
  assert.equal(first.runs[0].status,"completed");
  assert.equal(first.calls.length,7);
  assert.deepEqual(first.calls.slice(-3).map(c => c.step), ["repair","recheck","peer_recheck"]);
  await page.reload();
  await checkpoint("#messages .native-file");
  assert.equal(await by("#messages .native-file").count(), 4);
  const review = by("#messages .native-checks > summary");
  assert.match(await review.innerText(), /DeepSeek 起草，Kimi、千问 独立复核.*已返修 1 次/);
  assert.match(await by("#messages .file-review-note").innerText(), /两位模型已分别复核成稿.*已返修/);
  await review.click();
  await by("#messages .native-changes summary").click();
  assert.match(await by("#messages .change-before").first().innerText(),/80%/);
  assert.match(await by("#messages .change-after").first().innerText(),/75%/);
  const record = await by("#messages .native-checks").innerText();
  assert.match(record, /第 3 页.*75%.*80%/);
  for (const detail of ["SlideAudit", "Word", "openpyxl", "PDFium", "含封面共 4 页", "复算 2 项占比"]) {
    assert.ok(record.includes(detail),detail);
  }
  await review.click();
  for (const fmt of ["pptx","docx","xlsx","pdf"]) {
    const link = by('#messages .native-file[href$="/'+fmt+'"]');
    await link.scrollIntoViewIfNeeded();
    const [download] = await Promise.all([page.waitForEvent("download"), link.click()]);
    assert.ok(download.suggestedFilename().endsWith("."+fmt));
    const raw = fs.readFileSync(await download.path());
    assert.equal(raw.subarray(0,2).toString("ascii"), fmt === "pdf" ? "%P" : "PK");
  }
  assert.equal((await stats()).calls.length,first.calls.length);
  await page.setViewportSize({width:320,height:720});
  assert.ok(await by("#messages .native-downloads").evaluate(n => n.scrollWidth <= n.clientWidth+1));
  await by("#conversation-menu > summary").click();
  await by("#artifacts-toggle").click();
  await checkpoint("#artifacts-list .native-file");
  assert.equal(await by("#artifacts-list .native-file").count(), 4);
});

test("real session: Office Excel share correction is opt-in and checked on reopening", async t => {
  const {page,checkpoint,stats,officeOriginals} = await session(t);
  const by = selector => page.locator(selector);
  await page.setViewportSize({width:360,height:760});
  const {xlsx} = await officeOriginals(true);
  await by("#sources-open").click();
  async function open(input) {
    const [picker] = await Promise.all([page.waitForEvent("filechooser"),by("#source-upload").click()]);
    await picker.setFiles(input);
    await by(".source-name").filter({hasText:input.name}).click();
    await checkpoint("#source-copy-open");
    await by("#source-copy-open").click();
  }
  await open(xlsx);
  assert.match(await by("#source-preview-meta").innerText(),/C2。按表内合计复算，60 ÷ 80 为 75%/);
  assert.equal(await by("#source-copy-cell").inputValue(),"");
  assert.match(await by(".copy-share").innerText(),/80% → 75%/);
  await by(".copy-share").click();
  assert.equal(await by("#source-copy-sheet").inputValue(),"数据");
  assert.equal(await by("#source-copy-cell").inputValue(),"C2");
  assert.equal(await by("#source-copy-after").inputValue(),"75%");
  const [picker] = await Promise.all([page.waitForEvent("filechooser"),by("#source-copy-download").click()]);
  const [result] = await Promise.all([page.waitForEvent("download"),picker.setFiles(xlsx)]);
  assert.match(await by("#source-preview-content").textContent(),/C2 0.8（显示为 80%）/);
  assert.ok(fs.readFileSync(await result.path()).length > 500);
  await by("#source-copy-use").click();
  await checkpoint('#source-preview-title:has-text("修改版 2")');
  await checkpoint('#source-preview-content:has-text("0.75")');
  assert.match(await by("#source-preview-content").textContent(),/C2 0.75（显示为 75%）/);
  assert.doesNotMatch(await by("#source-preview-meta").innerText(),/按表内合计复算/);
  assert.equal(await by(".copy-share").count(),0);
  await by("#source-preview-back").click();
  assert.equal(await by(".source-row").count(),2);
  assert.equal(await by(".source-row input:checked").count(),1);
  assert.match(await by(".source-row:has(input:checked)").innerText(),/修改版 2/);
  assert.deepEqual((await stats()).calls, []);
});

test("real session: Office copies require the original and explicit edits without AI", async t => {
  const {page,checkpoint,stats,officeOriginals} = await session(t,{nativeOCR:true});
  const by = selector => page.locator(selector);
  await page.setViewportSize({width:360,height:760});
  const originals = await officeOriginals();
  await by("#sources-open").click();
  for (const [ext,input] of Object.entries(originals)) {
    const [upload] = await Promise.all([page.waitForEvent("filechooser"),by("#source-upload").click()]);
    await upload.setFiles(input);
    await checkpoint('.source-row [data-format="'+ext.toUpperCase()+'"]');
    await by(".source-name").filter({hasText:input.name}).click();
    await checkpoint("#source-copy-open");
    await by("#source-copy-open").click();
    const originalText = await by("#source-preview-content").textContent();
    if (ext === "pptx") {
      assert.equal(await by("#source-copy-slide").inputValue(),"2");
      assert.match(await by("#source-copy-before").inputValue(), /80%/);
      assert.match(await by("#source-copy-after").inputValue(), /75%/);
    } else if (ext === "docx") {
      await by("#source-copy-before").fill("仍需核实");
      await by("#source-copy-after").fill("已核实");
    } else if (ext === "xlsx") {
      assert.equal(await by("#source-copy-sheet option").count(),1);
      assert.doesNotMatch(originalText, /不公开/);
      await by("#source-copy-cell").fill("B2");
      await by("#source-copy-after").fill("已确认");
    } else await by("#source-copy-pages").fill("2,1");
    assert.ok(await by(".edit-copy-fields").evaluate(el => el.scrollWidth <= el.clientWidth+1));
    const [picker] = await Promise.all([page.waitForEvent("filechooser"), by("#source-copy-download").click()]);
    const [download] = await Promise.all([page.waitForEvent("download"),picker.setFiles(input)]);
    assert.equal(download.suggestedFilename(),"图书馆调查-修改副本."+ext);
    const copy = fs.readFileSync(await download.path());
    assert.equal(copy.subarray(0,2).toString("ascii"),ext === "pdf" ? "%P" : "PK");
    assert.ok(!copy.equals(input.buffer));
    assert.equal(await by("#source-preview-content").textContent(), originalText);
    if (["pdf","docx"].includes(ext)) {
      await by("#source-reflow").click();
      assert.match(await by("#dialog-fields").innerText(), /不保留原版式/);
      assert.equal(await by("#dialog-fields select").inputValue(),ext.toUpperCase());
      assert.equal(await by("#dialog-fields select option").count(),2);
      assert.equal(await by("#dialog-fields textarea").inputValue(),originalText.replace(/\r\n?/g,"\n"));
      await by("#dialog-fields textarea").fill("已核对的问卷\n\n60 人支持，占 75%。");
      const target = ext === "pdf" ? "docx" : "pdf";
      await by("#dialog-fields select").selectOption(target.toUpperCase());
      const [result] = await Promise.all([page.waitForEvent("download"), by("#dialog-submit").click()]);
      assert.equal(result.suggestedFilename(),"圆桌文字重排."+target);
      const bytes = fs.readFileSync(await result.path());
      assert.equal(bytes.subarray(0,2).toString("ascii"),target === "pdf" ? "%P" : "PK");
      await by("#form-dialog").waitFor({state:"hidden"});
      assert.equal(await by("#source-preview-content").textContent(),originalText);
      assert.ok(await by("#sources-dialog").isVisible());
      await by("#source-reflow").click();
      assert.equal(await by("#dialog-fields textarea").inputValue(),originalText.replace(/\r\n?/g,"\n"));
      await by("#dialog-cancel").click();
    }
    await by("#source-preview-back").click();
  }
  assert.equal(await by(".source-row").count(),4);
  assert.deepEqual((await stats()).calls, []);
  assert.deepEqual((await stats()).runs, []);
});

test("real session: PPTX page notes survive reload and disclose omitted hints without starting AI", async t => {
  const {page,checkpoint,stats,presentation} = await session(t);
  const by = selector => page.locator(selector);
  const buffer = await presentation(["销售简报", ...Array(21).fill("")]);
  await by("#sources-open").click();
  await by("#source-file").setInputFiles({name:"销售简报.pptx",buffer,
    mimeType:"application/vnd.openxmlformats-officedocument.presentationml.presentation"});
  await checkpoint(".source-row [data-format=PPTX]");
  await by("#sources-done").click();
  await checkpoint("#material-presentation");
  await page.setViewportSize({width:320,height:640});
  await page.reload();
  await checkpoint("#material-presentation");
  await by(".source-chip").click();
  await checkpoint(".source-slide-notes");
  assert.match(await by("#source-preview-meta").innerText(), /22 页.*未渲染/);
  assert.match(await by(".source-slide-notes summary").innerText(), /20 \/ 21 条/);
  assert.equal(await by(".source-slide-notes li").count(),20);
  assert.ok((await by("#source-preview-content").textContent()).endsWith("【第 22 页】"));
  await by(".source-slide-notes button").last().click();
  assert.equal(await page.evaluate(() => document.activeElement.textContent), "【第 21 页】");
  await by("#sources-done").click();
  await by("#material-presentation").click();
  assert.match(await by("#message-input").inputValue(), /逐页检查/);
  assert.deepEqual((await stats()).runs, []);
  assert.deepEqual((await stats()).calls, []);
});

test("real session: a narrow attachment draft offers editable prompts and a complete selection before sending",async t=>{
  const {page,checkpoint,stats} = await session(t);
  await page.setViewportSize({width:320,height:650});
  const by=selector=>page.locator(selector);
  const input=by("#message-input");
  const files=["方案明细甲","方案明细乙","读书记录","周一的报价"].map(name=>({
    name:name+".txt",mimeType:"text/plain",buffer:Buffer.from("费用记录 "+name)}));
  const add=async (offset,end)=>{
    await by("#sources-open").click();
    // Reopening the library first refreshes its revision. Use the visible
    // picker so a real click waits for that check on each browser.
    const [picker] = await Promise.all([page.waitForEvent("filechooser"),by("#source-upload").click()]);
    await picker.setFiles(files.slice(offset,end));
    await checkpoint(".source-row:nth-child("+end+")",0);
    await by("#sources-done").click();
  };
  await add(0,1);
  await checkpoint("#material-prompts",0);
  assert.equal(await by("#material-compare").isVisible(),false);
  assert.match(await by("#opening-title").innerText(),/这份材料/);
  await add(1,3);
  await checkpoint("#material-compare",0);
  assert.ok((await by("#composer").boundingBox()).y < 340);
  assert.ok(await by("#source-chips").evaluate(row=>row.scrollWidth<=row.clientWidth+1));
  assert.equal(await by(".source-chip:visible").count(),3);
  await add(3,4);
  await checkpoint(".source-more:has-text('+2')",0);
  await by(".source-more").click();
  await checkpoint("#sources-count:has-text('4 / 4')",0);
  await by("#sources-done").click();
  await page.reload();
  await checkpoint("#material-compare",0);
  await by("#material-compare").click();
  assert.match(await input.inputValue(),/对照所选材料.*原文依据/);
  assert.equal(await by("#ai-consent").isVisible(),false);
  assert.equal(await by("#material-prompts").isVisible(),false);
  await input.fill("对照材料找出费用差异");
  await by("#send-message").click();
  await checkpoint("#ai-consent-confirm",0);
  assert.match(await by("#consent-current-label").innerText(),/所选材料/);
  await by("#consent-current").check();
  assert.match(await by("#consent-scope").innerText(),/当前问题和所选 4 份/);
  await by("#ai-consent-cancel").click();
  assert.equal(await input.inputValue(),"对照材料找出费用差异");
  assert.equal((await stats()).calls.length,0);
});

test("real session: same-name photo thumbnails track selection and stay local to one chat",async t => {
  const {page,checkpoint}=await session(t);
  await page.setViewportSize({width:390,height:844});
  await page.locator("#message-input").fill("比较两张截图");
  await page.locator("#sources-open").click();
  const pictures = await page.evaluate(() => ["#222","#eee"].map((color,index) => {
    const canvas=document.createElement("canvas");
    canvas.width=144; canvas.height=192;
    const ctx=canvas.getContext("2d");
    ctx.fillStyle=color; ctx.fillRect(0,0,144,192);
    ctx.fillStyle=index?"#222":"#eee"; ctx.font="bold 46px sans-serif";
    ctx.fillText(index?"B":"A",54,110);
    return canvas.toDataURL().split(",")[1];
  }));
  await page.locator("#source-album-input").setInputFiles(pictures.map(content=>({
    name:"截图.png",mimeType:"image/png",buffer:Buffer.from(content,"base64")})));
  await checkpoint(".source-row:nth-child(2) .attachment-badge img",0);
  await page.waitForFunction(()=>document.querySelectorAll(".source-row .attachment-badge img").length===2);
  const images = area=>page.locator(area+" .attachment-badge img").evaluateAll(nodes=>nodes.map(n=>n.src));
  const thumbs=await images(".source-row");
  assert.notEqual(thumbs[0],thumbs[1]);
  assert.ok(thumbs.every(url=>url.startsWith("data:image/png;base64,")));
  await page.locator(".source-row input").first().uncheck();
  await page.waitForFunction(()=>document.querySelectorAll(".source-chip .attachment-badge img").length===1);
  assert.deepEqual(await images(".source-chip"),thumbs.slice(1));
  await page.locator("#sources-done").click();
  await page.locator(".source-chip").click();
  await checkpoint("#source-preview-content:has-text('120')",0);
  await page.locator("#source-preview-back").click();
  await page.locator(".source-remove").first().click();
  await page.locator(".source-delete-confirm button").filter({hasText:"删除"}).click();
  await page.waitForFunction(()=>document.querySelectorAll(".source-row").length===1);
  assert.deepEqual(await images(".source-row"),thumbs.slice(1));
  await page.locator("#sources-done").click();
  await page.locator("#mobile-new").click();
  await page.waitForFunction(()=>!document.querySelector(".attachment-badge img"));
  assert.equal(await page.evaluate(()=>[localStorage,sessionStorage].some(store =>
    Object.values(store).some(value=>String(value).includes("data:image/")))),false);
});

test("public site: visitors can choose mobile or web before opening the workspace", async t => {
  const {page}=await session(t,{guest:true});
  const api=[];
  page.on("request", req => {
    if (new URL(req.url()).pathname.startsWith("/api/")) api.push(req.url());
  });
  await page.goto(origin + "/");
  await page.locator("#overview").waitFor();
  await page.locator(".actions").getByRole("link",{name:"下载手机版"}).click();
  await page.locator("#instructions").waitFor();
  assert.equal(page.url(), origin + "/download/");
  await page.locator(".brand").click();
  await page.locator("#overview").waitFor();
  assert.equal(page.url(),origin + "/");
  assert.deepEqual(api,[]);
  await page.locator(".actions").getByRole("link",{name:"进入网页版"}).click();
  await page.locator("#guest-question").waitFor();
  assert.equal(page.url(),origin + appPath);
});

test("public site: old password reset links still reach the app without forwarding credentials to requests", async t => {
  const {page}=await session(t,{guest:true});
  const fields="reset_uid=demo&reset_token=test&next=outside.invalid";
  const leaked=[];
  page.on("request", req => {
    const url=new URL(req.url());
    if ((url.pathname!=="/" && url.search.includes("reset_token")) ||
        req.headers().referer?.includes("reset_token")) leaked.push(url.pathname);
  });
  for (const suffix of ["#"+fields,"?"+fields]) {
    await page.goto(origin + "/" + suffix,{waitUntil:"commit"});
    await page.locator("#recovery-confirm-form").waitFor();
    assert.equal(page.url(),origin + appPath);
  }
  assert.deepEqual(leaked,[]);
});

test("real session: email signup checks both entries locally, rotates CSRF, opens the workspace",async t => {
  const {page,checkpoint,stats}=await session(t,{guest:true});
  const sent=[];
  page.on("request",req=>{
    if(req.url().endsWith("/api/auth/register")) sent.push(Object.keys(req.postDataJSON()).sort());
  });
  await page.setViewportSize({width:360,height:800});
  await page.locator("#guest-login").click();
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

test("real session: visitor attachments stay on the page until a signed-in user approves importing them",async t => {
  const {page,checkpoint,stats} = await session(t,{guest:true});
  await page.setViewportSize({width:390,height:780});
  const posted = [];
  page.on("request",req => {
    if (req.method() === "POST") posted.push(new URL(req.url()).pathname);
  });
  const text = "帮我按下午两点开始的时间安排这两件事。";
  await page.locator("#guest-question").fill(text);
  await page.locator("#guest-more").click();
  const [picker] = await Promise.all([page.waitForEvent("filechooser"),
    page.locator('[data-picker="guest-file"]').click()]);
  await picker.setFiles(["单词练习","语法复习"].map(name => ({
    name:name+".txt",mimeType:"text/plain",buffer:Buffer.from(name+" 30 分钟"),
  })));
  await page.locator("#guest-continue").click();
  await page.locator("#tab-register").click();
  await page.locator("#auth-email").fill("guest-draft@example.test");
  for (const key of ["#auth-password","#auth-password-confirm"]) await page.locator(key).fill("Draft-testing-12-31");
  assert.deepEqual(posted,[]);
  await page.locator("#auth-submit").click();
  await checkpoint("#guest-review[open]");
  assert.equal(await page.locator("#guest-review-files button").count(),2);
  assert.equal(await page.locator("#message-input").inputValue(),"");
  assert.equal(await page.locator("#guest-edit").inputValue(),text);
  assert.deepEqual(posted,["/api/auth/register"]);
  await page.locator("#guest-later").click();
  await page.locator("#guest-resume").click();
  assert.deepEqual(posted,["/api/auth/register"]);
  await page.locator("#guest-accept").click();
  await checkpoint(".source-row:nth-child(2)");
  await page.locator("#sources-done").click();
  assert.equal(await page.locator("#message-input").inputValue(),text);
  assert.equal(await page.locator(".source-chip").count(),2);
  assert.equal(await page.locator("#guest-resume").isVisible(),false);
  assert.deepEqual((await stats()).calls,[]);
});

test("real session: a relative change follows the writer and uses only permitted start times",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const {schedule}=require("../fixtures/answer_charts.json");
  const ask = async (text,count,isolated=false) => {
    await page.locator("#message-input").fill(text);
    await page.locator("#send-message").click();
    await checkpoint("#ai-consent-confirm",count);
    assert.equal(await page.locator("#consent-audience").innerText(),"Low · Kimi");
    if (isolated) await page.locator("#consent-current").check();
    await page.locator("#ai-consent-confirm").click();
  };
  const edit="把开始时间往后挪半小时";
  await ask("@Kimi "+schedule.request,0);
  await checkpoint(".team-chat-bubble .answer-chart",1);
  await ask(edit,1);
  await checkpoint(".team-chat-bubble .chart-warning:has-text('早于你给出的 14:30')",2);
  await page.reload();
  await checkpoint(".team-chat-bubble .chart-warning:has-text('早于你给出的 14:30')",2);
  await ask(edit,2,true);
  await page.waitForFunction(() => document.querySelectorAll(".team-chat-bubble").length >= 3);
  assert.deepEqual((await stats()).calls.map(c=>[c.start,c.minutes,c.history,c.current]),
    [["14:00",210,1,false],["14:30",210,3,false],[undefined,undefined,1,true]]);
});

test("real session: a short PDF request confirms native delivery without making a call or changing the draft",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const input=page.locator("#message-input");
  const text="来份 PDF 吧";
  await input.fill(text);
  await page.locator("#send-message").click();
  await checkpoint("#ai-consent-confirm");
  assert.match(await page.locator("#ai-consent-text").innerText(),/将制作 PDF 新文件.*回读文件/);
  assert.doesNotMatch(await page.locator("#ai-consent-confirm").innerText(),/改用/);
  assert.deepEqual((await stats()).calls,[]);
  await page.locator("#ai-consent-cancel").click();
  assert.equal(await input.inputValue(),text);
  await input.fill("请生成 PDF，算了，文字就行，不用做文件");
  await page.locator("#send-message").click();
  await checkpoint("#ai-consent-confirm");
  assert.doesNotMatch(await page.locator("#ai-consent-text").innerText(),/无法生成|可下载的文件|将制作 PDF/);
  assert.equal((await stats()).calls.length,0);
});

test("real session: revised breaks are checked against user history, but an isolated turn inherits nothing",async t=>{
  const {page,checkpoint,stats} = await session(t);
  const {schedule} = require("../fixtures/answer_charts.json");
  const ask = async (text, isolated=false) => {
    await page.locator("#message-input").fill(text);
    await page.locator("#send-message").click();
    await checkpoint("#ai-consent-confirm");
    assert.match(await page.locator("#consent-audience").innerText(),/Low/);
    if (isolated) await page.locator("#consent-current").check();
    await page.locator("#ai-consent-confirm").click();
  };
  await page.setViewportSize({width:390,height:844});
  await ask(schedule.request);
  await checkpoint(".team-chat-bubble .answer-chart",1);
  await page.waitForFunction(() => {
    const reply = document.querySelector(".team-chat-message:not(.is-user)[data-message]");
    const viewport = document.querySelector("#chat-scroll").getBoundingClientRect();
    if (!reply) return false;
    const {top,bottom,width} = reply.getBoundingClientRect();
    return top >= viewport.top && top < viewport.top + 48 && bottom > viewport.bottom &&
      width > 340 && reply.querySelector(".team-chat-bubble").clientWidth === width &&
      reply.querySelector(".chart-copy")?.getBoundingClientRect().bottom <= viewport.bottom - 8;
  });
  await page.getByRole("button",{name:"查看最新消息"}).click();
  await page.waitForFunction(() => {
    const viewport = document.querySelector("#chat-scroll");
    return viewport.scrollHeight - viewport.scrollTop - viewport.clientHeight < 4;
  });
  await ask("按上面的日程，把每段之间的休息改成 5 分钟。");
  await checkpoint(".team-chat-bubble .chart-warning",2);
  const changed = (await stats()).calls.at(-1);
  assert.deepEqual([changed.minutes,changed.break],[210,5]);
  await page.reload();
  await checkpoint(".team-chat-bubble .chart-warning",2);
  assert.match(await page.locator(".chart-warning").innerText(),/休息 5 分钟/);
  assert.equal(await page.locator(".team-chat-bubble .answer-chart").count(),1);
  await ask("把每段之间的休息改成 6 分钟。",true);
  await page.waitForFunction(() => document.querySelectorAll(".team-chat-bubble").length >= 3);
  const isolated = (await stats()).calls.at(-1);
  assert.deepEqual([isolated.current,isolated.history,isolated.minutes],[true,1,undefined]);
});

test("real session: a schedule lookup is visible before consent and only transmitted with approved context",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const {schedule}=require("../fixtures/answer_charts.json");
  const by=s=>page.locator(s);
  await page.setViewportSize({width:390,height:844});
  const ask=async (text,count)=>{
    await by("#message-input").fill(text);
    await by("#send-message").click();
    await checkpoint("#ai-consent-confirm",count);
    assert.equal(await by("#consent-audience").innerText(),"Low · Kimi",text);
  };
  await ask("@Kimi "+schedule.request,0);
  await by("#ai-consent-confirm").click();
  await checkpoint(".team-chat-bubble .answer-chart",1);
  const reason=by("#ai-consent-text");
  for(const [q,value] of [["那我几点能结束？","18:20 结束"],["背单词总共要多久？","90 分钟"],["一共休息多久？","5 次，共 50 分钟"]]) {
    await ask(q,1);
    assert.ok((await reason.innerText()).includes(value),await reason.innerText());
    await by("#consent-current").check();
    assert.equal(await reason.innerText(),"模型看不到上一张时间表。");
    await by("#consent-current").uncheck();
    assert.ok((await reason.innerText()).includes(value));
    if (q!=="一共休息多久？") await by("#ai-consent-cancel").click();
  }
  assert.equal((await stats()).calls.length,1);
  await by("#ai-consent-confirm").click();
  await checkpoint(".team-chat-bubble:has-text('休息共 5 次')",2);
  assert.match(await by(".team-chat-bubble").last().innerText(),/模型给出的 4 次.*不符/);
  const call=(await stats()).calls.at(-1);
  assert.equal(call.recap_prompt,true);
  assert.equal(call.provider,"kimi");
  assert.deepEqual(call.recap,{requested:"breaks",start:"14:00",end:"18:20",task_minutes:210,
    break_count:5,break_minutes:50,elapsed_minutes:260});
});

test("real session: a schedule lookup without history omits the timetable from the actual request",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const {schedule}=require("../fixtures/answer_charts.json");
  const by=s=>page.locator(s);
  await by("#message-input").fill("@Kimi "+schedule.request);
  await by("#send-message").click();
  await checkpoint("#ai-consent-confirm",0);
  await by("#ai-consent-confirm").click();
  await checkpoint(".team-chat-bubble .answer-chart",1);
  await page.reload();
  await checkpoint(".team-chat-bubble .answer-chart",1);
  await by("#message-input").fill("那我几点能结束？");
  await by("#send-message").click();
  await checkpoint("#ai-consent-confirm",1);
  assert.match(await by("#ai-consent-text").innerText(),/18:20 结束/);
  await by("#consent-current").check();
  await by("#ai-consent-confirm").click();
  await checkpoint(".team-chat-bubble:has-text('请贴出上一份时间表')",2);
  const call=(await stats()).calls.at(-1);
  assert.deepEqual([call.current,call.history,call.recap_prompt,call.recap],[true,1,false,null]);
});

test("real session: a missing item from a numbered request stays visible as a warning after reload",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const by=s=>page.locator(s);
  await page.setViewportSize({width:390,height:844});
  await by("#message-input").fill("@Kimi 14:00 开始：\n1. 阅读一小时\n2. 写作半小时\n3. 练琴30分钟");
  await by("#send-message").click();
  await checkpoint("#ai-consent-confirm",0);
  await by("#ai-consent-confirm").click();
  for (const reload of [false,true]) {
    if (reload) await page.reload();
    await checkpoint(".team-chat-bubble .chart-warning:has-text('写作')",1);
    assert.match(await by(".chart-warning").innerText(),/没有单列“写作”（30 分钟）/);
    assert.match(await by(".team-chat-bubble").innerText(),/15:10–15:40 练琴/);
    assert.equal(await by(".answer-chart,.schedule-try").count(),0);
  }
  const [call]=(await stats()).calls;
  assert.equal(call.provider,"kimi");
  assert.deepEqual(call.schedule_check,{start:"14:00",earliest_end_without_breaks:"16:00",task_minutes:120,
    tasks:[{label:"阅读",minutes:60},{label:"写作",minutes:30},{label:"练琴",minutes:30}]});
});

test("real session: trying a schedule preserves the draft and the answer without any new model call",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const {schedule}=require("../fixtures/answer_charts.json");
  const by=s=>page.locator(s);
  await page.setViewportSize({width:390,height:844});
  await by("#message-input").fill("@Kimi "+schedule.request);
  await by("#send-message").click();
  await checkpoint("#ai-consent-confirm",0);
  await by("#ai-consent-confirm").click();
  await checkpoint(".team-chat-bubble .schedule-try",1);
  const draft="周末也想按这个顺序复习。";
  const answer=await by(".team-chat-bubble .answer-chart").textContent();
  await by("#message-input").fill(draft);
  await by(".schedule-try").click();
  const panel=by("dialog.schedule-trial[open]");
  await panel.locator(".trial-pause").fill("5");
  assert.match(await panel.locator(".trial-status").innerText(),/17:55 结束，比原计划提前 25 分钟/);
  assert.equal(await panel.locator(".chart-slot").count(),11);
  // Some phones shorten the entire layout, while others pan a smaller
  // visual viewport over it. A focused field must not sit behind the footer.
  for (const [width,height,space,offset] of [[320,244,244,0],[844,190,190,0],[320,568,244,55],[390,844,310,0]]) {
    await page.setViewportSize({width,height});
    await panel.locator(".trial-pause").focus();
    const obscured=await panel.evaluate(async (dialog,{space,offset})=>{
      const viewport=window.visualViewport;
      Object.defineProperty(viewport,"height",{configurable:true,value:space});
      Object.defineProperty(viewport,"offsetTop",{configurable:true,value:offset});
      dialog.querySelector(".chart-body").scrollTop=0;
      viewport.dispatchEvent(new Event("resize"));
      for (let i=0;i<4;i++) await new Promise(requestAnimationFrame);
      return [".trial-start",".trial-pause",".trial-status",".trial-copy-action",".chart-heading button"].filter(s=>{
        const target=dialog.querySelector(s), box=target.getBoundingClientRect();
        return box.top<offset-1 || box.bottom>offset+space+1 ||
          !target.contains(document.elementFromPoint(box.left+box.width/2,box.top+box.height/2));
      });
    },{space,offset});
    assert.deepEqual(obscured,[],String([width,height,space,offset]));
  }
  await page.evaluate(()=>{
    delete window.visualViewport.height;
    delete window.visualViewport.offsetTop;
    window.visualViewport.dispatchEvent(new Event("resize"));
  });
  await page.keyboard.press("Escape");
  await by("dialog.schedule-trial").waitFor({state:"detached"});
  assert.equal(await by("#message-input").inputValue(),draft);
  assert.equal(await by(".team-chat-bubble .answer-chart").textContent(),answer);
  assert.equal((await stats()).calls.length,1);
  await page.reload();
  await checkpoint(".team-chat-bubble .schedule-try",1);
  assert.equal(await by(".team-chat-bubble .answer-chart").textContent(),answer);
});

test("real session: a complete schedule table expands locally and conflicting minutes stay in the original",async t=>{
  const {page,checkpoint,stats}=await session(t);
  const by=selector=>page.locator(selector);
  await page.setViewportSize({width:320,height:650});
  const ask=async suffix=>{
    await by("#message-input").fill("@Kimi 帮我安排晨读和复述"+suffix);
    await by("#send-message").click();
    await by("#ai-consent-confirm").click();
  };
  await ask("。");
  await checkpoint(".team-chat-bubble .chart-slot",1);
  assert.deepEqual(await by(".chart-task").allTextContents(),["晨读","休息","复述"]);
  await by(".chart-zoom").click();
  const modal=by("dialog.chart-viewer");
  await modal.getByRole("button",{name:"原文",exact:true}).click();
  assert.equal(await modal.locator("tbody tr").count(),3);
  assert.deepEqual(await modal.locator("tbody tr").nth(1).locator("td").allTextContents(),["8:30","8:40","休息","10"]);
  await modal.getByRole("button",{name:"任务",exact:true}).click();
  assert.match(await modal.locator(".chart-summary").innerText(),/任务 50 分.*休息 10 分/);
  await page.keyboard.press("Escape");
  await modal.waitFor({state:"detached"});
  assert.equal(await by(".chart-slot").count(),3);
  assert.equal((await stats()).calls.length,1);
  await ask("，给另一个版本。");
  await checkpoint(".team-chat-bubble .chart-warning",2);
  await page.reload();
  await checkpoint(".team-chat-bubble .chart-warning",2);
  const last=by(".team-chat-bubble").last();
  assert.equal(await last.locator(".answer-chart").count(),0);
  assert.equal(await last.locator("tbody tr").nth(1).locator("td").last().innerText(),"15");
  assert.match(await last.locator(".chart-warning").innerText(),/10 分钟.*15 分钟/);
  assert.equal(await by(".answer-chart").count(),1);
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
  await page.getByRole("button",{name:"报告操作",exact:true}).click();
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
