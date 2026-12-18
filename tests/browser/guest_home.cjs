const {test} = require("node:test");
const assert = require("node:assert/strict");
const {isolatedPage, launch, members} = require("./isolated.cjs");

async function visitor(t, mobile = true) {
  const browser = await launch(), errors = [], posted = [];
  t.after(async () => {
    await browser.close();
    assert.deepEqual(errors, []);
  });
  const page = await isolatedPage(browser, errors, mobile, members, {guest:true});
  page.on("request", request => {
    if (request.method() !== "GET") posted.push(new URL(request.url()).pathname);
  });
  return {page, posted, question:page.locator("#guest-question")};
}

test("classroom shortcuts are editable, mobile-safe and private until confirmed", async t => {
  const {page,posted,question} = await visitor(t);
  for (const width of [320,390,1280]) {
    await page.setViewportSize({width,height:790});
    assert.equal(await page.locator("#guest-tasks button:visible").count(),3);
    assert.ok(await page.locator("#guest-tasks").evaluate(n => n.scrollWidth <= n.clientWidth+1));
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  }
  await page.locator("#guest-tasks [data-task=classwork]").click();
  assert.match(await question.inputValue(),/4页.*PPT.*Excel/);
  assert.ok(await page.locator("#guest-tasks").isHidden());
  for (const [name,task,expected] of [["调查.pptx","check",/核对原始要求/],["表格.xlsx","edit",/修订后的 Excel/]]) {
    await question.fill("");
    const [picker] = await Promise.all([page.waitForEvent("filechooser"),page.locator("#guest-tasks [data-task="+task+"]").click()]);
    await picker.setFiles({name,mimeType:"application/octet-stream",buffer:Buffer.from("local-only")});
    assert.match(await question.inputValue(),expected);
    assert.equal(await page.locator("#guest-files button").count(),1);
    await page.locator("#guest-files button").click();
  }
  assert.deepEqual(posted,[]);
});

test("classroom example compares a draft and offers both real downloads without submitting a draft", async t => {
  const {page,posted,question} = await visitor(t);
  const example = page.locator("#classroom-example");
  for (const [width,height] of [[320,568],[390,844],[1280,720]]) {
    await page.setViewportSize({width,height});
    await page.locator("#guest-see-files").click();
    assert.equal(await example.locator("#classroom-rate").textContent(),"60%");
    assert.equal(await example.locator("#classroom-result").isVisible(),false);
    const toggle = example.locator("#classroom-toggle");
    await toggle.press("Enter");
    assert.equal(await example.locator("#classroom-count").textContent(),"60");
    assert.equal(await example.locator("#classroom-rate").textContent(),"75%");
    assert.match(await example.locator("#classroom-slide").textContent(),/80 人中/);
    assert.equal(await example.evaluate(n => n.scrollWidth <= n.clientWidth && n.clientWidth < innerWidth),true);
    if (width===390) {
      for (const ext of ["pptx","xlsx"]) {
        // Native downloads bypass the offline page router. Verify the same
        // origin, filename and exact response using the isolated fixture.
        const link = example.locator("a[download$='."+ext+"']");
        const file = Buffer.from(await link.evaluate(async a => {
          const url = new URL(a.href);
          if (url.origin !== location.origin || !a.download) throw new Error("Invalid download target");
          const response = await fetch(a.href);
          if (!response.ok) throw new Error(String(response.status));
          return Array.from(new Uint8Array(await response.arrayBuffer()));
        }));
        assert.equal(file.subarray(0,2).toString(),"PK");
        assert.ok(file.equals(require("node:fs").readFileSync(require("node:path").join(__dirname,"../../static/examples/library."+ext))));
      }
    }
    await toggle.click();
    assert.equal(await example.locator("#classroom-rate").textContent(),"60%");
    await page.keyboard.press("Escape");
    await example.waitFor({state:"hidden"});
    assert.equal(await question.inputValue(),"");
  }
  assert.deepEqual(posted,[]);
});

test("guest composer and account forms have no discussion preview shortcut", async t => {
  const {page,posted,question} = await visitor(t);
  assert.equal(await page.locator(".guest-main [aria-controls=discussion-example], .auth-card [aria-controls=discussion-example]").count(),0);
  for (const width of [320,390,1280]) {
    await page.setViewportSize({width,height:800});
    await question.fill("先写下我的问题");
    await page.locator("#guest-login").click();
    await page.locator("#auth-email").waitFor();
    assert.ok(await page.locator("#auth-forgot").isVisible());
    await page.locator("#auth-forgot").click();
    await page.locator("#recovery-email").waitFor();
    await page.locator("#auth-back").click();
    await page.locator("#tab-register").click();
    await page.locator("#auth-password-confirm").waitFor();
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.locator("#guest-back").click();
    assert.equal(await question.inputValue(),"先写下我的问题");
  }
  assert.deepEqual(posted,[]);
});

test("a visual-only keyboard resize keeps guest and signed-in editors above the keys without overriding pinch zoom", async t => {
  const browser = await launch(), errors = [];
  t.after(async () => { await browser.close(); assert.deepEqual(errors,[]); });
  for (const guest of [true,false]) {
    const page = await isolatedPage(browser,errors,true,members,{guest});
    await page.setViewportSize({width:390,height:844});
    const resize = (height,top,scale=1) => page.evaluate(async ({height,top,scale}) => {
      Object.defineProperties(visualViewport, {
        height:{value:height,configurable:true}, offsetTop:{value:top,configurable:true},
        scale:{value:scale,configurable:true},
      });
      visualViewport.dispatchEvent(new Event("resize"));
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    },{height,top,scale});
    const input = page.locator(guest ? "#guest-question" : "#message-input");
    const send = page.locator(guest ? "#guest-continue" : "#send-message");
    const draft = "给我写一份时间规划。".repeat(35);
    await input.fill(draft);
    const check = async (node, height, top) => {
      const box = await node.boundingBox();
      assert.ok(box && box.y >= top && box.y+box.height <= top+height+1,
        JSON.stringify({guest,height,top,box,node:String(node)}));
    };
    for (const [height,top] of [[414,0],[328,92],[264,18]]) {
      await resize(height,top);
      await check(input,height,top);
      await check(send,height,top);
      assert.equal(await input.inputValue(),draft);
    }
    if (!guest) {
      await send.click();
      await check(page.locator("#ai-consent-confirm"),264,18);
      await check(page.locator("#ai-consent-cancel"),264,18);
      await page.locator("#ai-consent-cancel").click();
      assert.equal(await input.inputValue(),draft);
    }
    const shell = page.locator(guest ? "#guest-home" : "#app-shell");
    await resize(360,126,2);
    assert.ok((await shell.boundingBox()).height > 780);
    await resize(844,0);
    await check(send,844,0);
    assert.equal(await input.inputValue(),draft);
    await page.close();
  }
});

test("both mobile pickers follow the visible keyboard and dismiss without loss of text or a stray upload", async t => {
  const browser = await launch(), errors=[], posts=[];
  t.after(async()=>{await browser.close();assert.deepEqual(errors,[]);});
  for (const guest of [true,false]) {
    const page=await isolatedPage(browser,errors,true,members,{guest});
    page.on("request",request=>{
      if (request.method()==="POST" && !request.url().includes("/drafts")) posts.push(request.url());
    });
    await page.emulateMedia({reducedMotion:"reduce"});
    await page.setViewportSize({width:390,height:844});
    const toggle=page.locator(guest?"#guest-more":"#sources-open");
    const picker=page.locator(guest?"#guest-pickers":"#sources-dialog");
    const input=page.locator(guest?"#guest-question":"#message-input");
    const grip=picker.getByRole("button",{name:"收起附件菜单"});
    await input.fill("给这份材料起个名字。");
    await toggle.tap();
    await grip.waitFor();
    assert.ok(await picker.evaluate(n=>n.matches(":modal")));
    for(const [height,top] of [[285,40],[192,90],[844,0]]) {
      await page.evaluate(({height,top})=>{
        Object.defineProperties(visualViewport,{
          height:{value:height,configurable:true},offsetTop:{value:top,configurable:true},
        });
        visualViewport.dispatchEvent(new Event("resize"));
      },{height,top});
      const box=await picker.boundingBox();
      assert.ok(box.y>=top && Math.abs(box.y+box.height-height-top)<1,JSON.stringify({guest,box,height,top}));
    }
    const touch={pointerType:"touch",pointerId:1,isPrimary:true,clientX:180,clientY:620};
    await grip.dispatchEvent("pointerdown",touch);
    await grip.dispatchEvent("pointercancel",touch);
    await grip.dispatchEvent("pointerup",{...touch,clientY:715});
    assert.ok(await picker.isVisible());
    await grip.dispatchEvent("pointerdown",touch);
    await grip.dispatchEvent("pointerup",{...touch,clientY:715});
    await picker.waitFor({state:"hidden"});
    assert.ok(await toggle.evaluate(n=>n===document.activeElement));
    await toggle.tap();
    await grip.waitFor();
    await page.touchscreen.tap(190,145);
    await picker.waitFor({state:"hidden"});
    assert.equal(await input.inputValue(),"给这份材料起个名字。");
    assert.deepEqual(posts,[]);
    await page.close();
  }
});

test("visitor layout keeps the mobile drawer, camera picker and example keyboard accessible", async t => {
  const {page, posted, question} = await visitor(t);
  for (const [width,height] of [[320,568],[390,844],[390,322],[768,640],[1280,720]]) {
    await page.setViewportSize({width,height});
    await page.waitForFunction(width => document.querySelector("#guest-nav").hidden === (width <= 760), width);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    const bounds = await page.locator("#guest-form").boundingBox();
    assert.ok(bounds.x >= 0 && bounds.width <= 768 && bounds.y + bounds.height < height);
    if (width === 390 && height > 500) assert.ok(Math.abs(bounds.y + bounds.height/2 - height/2) < 24);
    const more = page.locator("#guest-more");
    await more.press("Enter");
    await page.locator("#guest-pickers").evaluate(async node=>{await Promise.all(node.getAnimations().map(a=>a.finished));});
    const box = await page.locator("#guest-pickers").boundingBox();
    assert.ok(box.x >= 0 && box.y >= 0 && box.x + box.width <= width && box.y + box.height <= height);
    const choices=page.locator("#guest-pickers [data-picker]");
    assert.deepEqual((await choices.allTextContents()).map(s=>s.trim()),["相机","相册","文件"]);
    const sheet = width <= 760 || (width <= 980 && await page.evaluate(()=>matchMedia("(pointer: coarse)").matches));
    if (sheet) {
      assert.ok(Math.abs(box.y+box.height-height)<1);
      assert.equal(box.width,Math.min(width,540));
      assert.ok(await choices.evaluateAll(nodes=>nodes.every(n=>n.offsetTop===nodes[0].offsetTop && n.clientHeight>=76)));
    } else assert.ok(box.width<=240);
    assert.equal(await page.locator("#guest-camera").getAttribute("capture"),"environment");
    assert.equal(await page.locator("#guest-album").getAttribute("capture"),null);
    await page.keyboard.press("ArrowDown");
    assert.equal(await page.evaluate(() => document.activeElement.dataset.picker),"guest-album");
    await page.keyboard.press("Escape");
    assert.equal(await page.evaluate(() => document.activeElement.id),"guest-more");
    if (width <= 760) {
      await page.locator("#guest-expand").click();
      assert.equal(await question.evaluate(n => n.closest(".guest-body").inert),true);
      await page.keyboard.press("Escape");
      assert.equal(await question.evaluate(n => n.closest(".guest-body").inert),false);
    }
  }
  await page.locator("#guest-appearance").selectOption("dark");
  assert.equal(await page.locator("html").getAttribute("data-theme"),"dark");
  assert.equal(await page.locator("#appearance").inputValue(),"dark");
  await page.locator("[data-example=study]").click();
  await page.locator("#discussion-example .answer-chart").first().waitFor();
  const viewer = page.locator("#discussion-example dialog.chart-viewer");
  await page.locator("#discussion-example .chart-zoom").click();
  await viewer.waitFor();
  assert.equal(await viewer.locator(".chart-slot").count(),11);
  await page.keyboard.press("Escape");
  await viewer.waitFor({state:"detached"});
  assert.ok(await page.locator("#discussion-example").isVisible());
  await page.keyboard.press("Escape");
  await page.locator("#guest-collapse").click();
  assert.equal(await page.locator("#guest-nav").isVisible(),false);
  await page.locator("#guest-expand").click();
  await page.locator("#guest-new").click();
  assert.equal(await page.evaluate(() => document.activeElement.id),"guest-question");
  assert.deepEqual(posted,[]);
});

test("dropping files or pasting a screenshot only stages local visitor attachments", async t => {
  const {page,posted,question} = await visitor(t,false);
  await question.fill("保留草稿");
  const result = await question.evaluate(input => {
    const files = new DataTransfer();
    files.items.add(new File(["note"],"笔记.txt",{type:"text/plain"}));
    const send = type => {
      const event = new Event(type,{bubbles:true,cancelable:true});
      Object.defineProperty(event,type==="paste"?"clipboardData":"dataTransfer",{value:files});
      return input.dispatchEvent(event);
    };
    const panel = document.querySelector(".guest-body .attachment-drop");
    const over = send("dragover"), hint = panel.getBoundingClientRect().height;
    send("dragleave");
    const closed = panel.hidden;
    send("dragenter");
    const dropped = send("drop");
    files.items.clear();
    files.items.add(new File(["img"],"截图.png",{type:"image/png"}));
    const pasted = send("paste");
    files.setData("text/plain","有文字的网页选区");
    const mixed = send("paste");
    files.items.clear();
    files.setData("text/plain","普通文字");
    const text = send("paste"), moveText = send("drop");
    return [over,hint>0,closed,dropped,panel.hidden,pasted,mixed,text,moveText];
  });
  assert.deepEqual(result,[false,true,true,false,true,false,true,true,true]);
  assert.equal(await page.locator("#guest-files button").count(),2);
  assert.equal(await question.inputValue(),"保留草稿");
  assert.deepEqual(posted,[]);
});

test("visitor draft and attachment stay out of requests and storage after a failed login", async t => {
  const {page,posted,question} = await visitor(t);
  const draft = "我的私有草稿🪷";
  await question.fill(draft);
  await question.dispatchEvent("keydown",{key:"Enter",isComposing:true});
  assert.ok(await question.isVisible());
  await question.press("Shift+Enter");
  const pending = await question.inputValue();
  assert.ok(pending.includes("\n"));
  const file = (name) => ({name, mimeType:"text/plain",buffer:Buffer.from("草稿")});
  await page.locator("#guest-file").setInputFiles(file("memo.xyz"));
  assert.match(await page.locator("#guest-notice").innerText(),/暂不支持/);
  await page.locator("#guest-file").setInputFiles(file("memo.txt"));
  assert.equal(await page.locator("#guest-files button").count(),1);
  await question.press("Enter");
  assert.ok(await page.locator("#guest-draft-note").isVisible());
  assert.deepEqual(posted,[]);
  const sent = [];
  await page.route("**/api/auth/login",route => {
    sent.push(Object.keys(route.request().postDataJSON()).sort());
    return route.fulfill({status:401,json:{error:"未能登录",code:"credential_invalid"}});
  });
  await page.locator("#auth-email").fill("example@example.test");
  await page.locator("#auth-password").fill("fixture-only");
  await page.locator("#auth-password-toggle").click();
  await page.locator("#auth-submit").click();
  await page.locator("#auth-error").waitFor();
  await page.locator("#guest-back").click();
  assert.equal(await question.inputValue(),pending);
  assert.equal(await page.locator("#auth-password").inputValue(),"");
  assert.equal(await page.locator("#auth-password").getAttribute("type"),"password");
  assert.equal(await page.locator("#auth-email").inputValue(),"");
  await page.locator("#guest-files button").click();
  assert.equal(await page.locator("#guest-files").isVisible(),false);
  assert.deepEqual(sent,[["email","password"]]);
  assert.deepEqual(posted,["/api/auth/login"]);
  const storage = await page.evaluate(() => JSON.stringify([localStorage,sessionStorage]));
  assert.ok(!storage.includes(draft) && !storage.includes("memo.txt"));
});

test("reviewing a visitor question preserves the signed-in draft and validates the combined Unicode limit",async t => {
  const {page,posted,question} = await visitor(t,false);
  const oldText = "账号里的草稿";
  await page.route("**/api/auth/login",route => route.fulfill({json:{
    authenticated:true, user:{id:1,email:"first@example.test",display_name:"测试"},
  }}));
  await page.route("**/api/drafts?*",route => route.fulfill({json:{drafts:[
    {content:oldText,conversation_id:null,updated_at:new Date().toISOString()},
  ]}}));
  const long = "🌙".repeat(12000);
  await question.fill(long + "好");
  assert.equal(await page.locator("#guest-continue").isDisabled(),true);
  await question.fill(long);
  await page.locator("#guest-continue").click();
  await page.locator("#auth-email").fill("first@example.test");
  await page.locator("#auth-password").fill("fixture-only");
  await page.locator("#auth-submit").click();
  await page.locator("#guest-review").waitFor();
  const editor = page.locator("#message-input"), accept = page.locator("#guest-accept");
  assert.equal(await editor.inputValue(),oldText);
  assert.equal(await accept.isDisabled(),true);
  assert.match(await page.locator("#guest-merge-note").innerText(),/合并后超过/);
  await page.locator("#guest-edit").fill("另一个问题");
  await page.keyboard.press("Escape");
  assert.equal(await editor.inputValue(),oldText);
  await page.locator("#guest-resume").click();
  assert.equal(await page.locator("#guest-edit").inputValue(),"另一个问题");
  assert.deepEqual(posted,["/api/auth/login"]);
  await accept.click();
  assert.equal(await editor.inputValue(),oldText + "\n\n另一个问题");
  assert.equal(await question.inputValue(),"");
  assert.equal(await page.locator("#guest-edit").inputValue(),"");
  assert.equal(await page.locator("#ai-consent").isVisible(),false);
});

test("closed registration stays closed, invitation-only signup still requires an invitation",async t => {
  const {page,posted} = await visitor(t,false);
  for (const mode of ["closed","invite"]) {
    await page.route("**/api/auth/me",route => route.fulfill({json:{authenticated:false,registration_mode:mode}}));
    await page.reload();
    await page.locator("#guest-home").waitFor();
    assert.equal(await page.locator("#guest-register").isVisible(),mode === "invite");
    if (mode === "closed") {
      await page.locator("#guest-login").click();
      assert.equal(await page.locator("#tab-register").isVisible(),false);
    } else {
      await page.locator("#guest-register").click();
      assert.equal(await page.locator("#auth-invite:required").isVisible(),true);
    }
  }
  assert.deepEqual(posted,[]);
});
