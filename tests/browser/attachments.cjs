const {test} = require("node:test");
const assert = require("node:assert/strict");
const {isolatedPage, launch} = require("./isolated.cjs");

test("attachment picker opens camera, multi-photo and document inputs separately, without sending on cancel",async t => {
  const browser=await launch(); t.after(()=>browser.close());
  const errors=[], posts=[];
  const page=await isolatedPage(browser,errors,true);
  page.on("request",r=>{ if(r.method()==="POST"&&!r.url().includes("/drafts")) posts.push(r.url()); });
  const dlg=page.locator("#sources-dialog");
  const open=page.locator("#sources-open");
  await page.setViewportSize({width:390,height:844});
  await open.click();
  await dlg.waitFor();
  await page.waitForFunction(()=>document.querySelector("#sources-dialog").getBoundingClientRect().bottom<=innerHeight+.5);
  assert.ok((await dlg.boundingBox()).height<360);
  const box = await dlg.boundingBox();
  assert.ok(box.x===0 && box.width===390 && Math.abs(box.y+box.height-844)<1);
  const actions = await dlg.locator(".source-action").evaluateAll(nodes=>nodes.map(n=>n.getBoundingClientRect().toJSON()));
  assert.equal(actions.length,3);
  assert.ok(actions.every((item,i)=>item.y===actions[0].y && item.height>=76 && (!i || item.x>actions[i-1].right)));
  await dlg.locator("#source-camera").focus();
  await page.keyboard.press("ArrowRight");
  assert.equal(await page.evaluate(()=>document.activeElement.id),"source-album");
  assert.equal(await page.locator("#sources-done").isVisible(),false);
  for (const [label,id,multiple,camera] of [["相机","source-camera-input",false,true],
      ["相册","source-album-input",true,false],["文件","source-file",true,false]]) {
    const [chooser] = await Promise.all([page.waitForEvent("filechooser"),
      dlg.getByRole("button",{name:label,exact:true}).click()]);
    const input=chooser.element();
    assert.equal(await input.getAttribute("id"),id);
    assert.equal(chooser.isMultiple(),multiple);
    assert.equal(await input.getAttribute("capture"),camera ? "environment":null);
    if(label!=="文件") assert.equal(await input.getAttribute("accept"),"image/*");
    await chooser.setFiles([]);
    assert.equal(await dlg.isVisible(),true);
  }
  await page.locator("#source-paste-toggle").click();
  await page.locator("#source-paste-text").fill("切换后仍然保留这段文字");
  await page.locator("#source-link-toggle").click();
  assert.equal(await page.locator("#source-paste-form").isVisible(),false);
  await page.locator("#source-url").fill("https://example.invalid/quote");
  await page.locator("#source-paste-toggle").click();
  assert.equal(await page.locator("#source-paste-text").inputValue(),"切换后仍然保留这段文字");
  await page.locator("#source-paste-toggle").click();
  await page.locator("#source-album-input").setInputFiles([{name:"a.csv",mimeType:"text/csv",buffer:Buffer.from("a,b")}]);
  assert.match(await page.locator("#sources-error").innerText(),/图片/);
  await page.locator("#source-file").setInputFiles([{name:"big.pdf",mimeType:"application/pdf",buffer:Buffer.alloc(2097153)}]);
  assert.match(await page.locator("#sources-error").innerText(),/2 MB/);
  await page.locator("#source-album-input").setInputFiles(Array.from({length:9},(_,i)=>({
    name:"file"+i+".jpg",mimeType:"image/jpeg",buffer:Buffer.from("x")})));
  assert.match(await page.locator("#sources-error").innerText(),/最多 8 份/);
  await page.keyboard.press("Escape");
  assert.equal(await page.evaluate(()=>document.activeElement.id),"sources-open");
  await open.click(); await dlg.waitFor();
  const reopened = await dlg.boundingBox();
  await page.mouse.click(reopened.x + 24, reopened.y - 30);
  assert.equal(await dlg.isVisible(),false);
  assert.deepEqual(posts,[]);
  assert.deepEqual(errors,[]);
});

test("mobile uploads explain proxy errors, keep the draft and preserve API guidance",async t=>{
  const browser=await launch(); t.after(()=>browser.close());
  const errors=[], page=await isolatedPage(browser,errors,true);
  const draft=page.locator("#message-input");
  await draft.fill("请核对图片中的数字");
  await page.locator("#sources-open").click();
  const photo={name:"IMG_test.jpg",mimeType:"image/jpeg",buffer:Buffer.alloc(1199437)};
  const doc={name:"notes.pdf",mimeType:"application/pdf",buffer:Buffer.from("test")};
  let response, posts=0;
  await page.route("**/api/draft-sources/**",route=>{
    posts++;
    return route.fulfill(response);
  });
  const cases=[
    [413,photo,/IMG_test\.jpg.*图片超过.*裁剪/],
    [413,doc,/notes\.pdf.*文件超过.*拆分/],
    [403,photo,/未通过验证.*刷新/],
    [504,photo,/确认上传结果.*材料列表/],
    [413,photo,/服务端文件限制说明/,"服务端文件限制说明"],
  ];
  for(const [status,file,expected,detail] of cases){
    response=detail ? {status,json:{error:detail}} : {status,contentType:"text/html",body:"<h1>proxy error</h1>"};
    const input=page.locator(file===photo?"#source-album-input":"#source-file");
    await input.setInputFiles(file);
    const message=page.locator("#sources-error").filter({hasText:expected});
    await message.waitFor();
    assert.doesNotMatch(await message.innerText(),/proxy error|服务暂时无法响应/);
    assert.equal(await draft.inputValue(),"请核对图片中的数字");
  }
  assert.equal(posts,cases.length);
  assert.deepEqual(errors,[]);
});

test("attachment sheet adapts to rotation, keeps small screens scrollable and returns to the desktop anchor",async t=>{
  const browser=await launch(); t.after(()=>browser.close());
  const errors=[], page=await isolatedPage(browser,errors,true);
  const dlg=page.locator("#sources-dialog"), open=page.locator("#sources-open");
  await page.emulateMedia({reducedMotion:"reduce"});
  await page.setViewportSize({width:320,height:568});
  await open.click();
  await dlg.waitFor();
  for (const [width,height] of [[320,568],[568,205],[390,844],[1280,812],[320,650]]) {
    await page.setViewportSize({width,height});
    await page.waitForFunction(w=>{
      const menu=document.getElementById("sources-dialog").getBoundingClientRect();
      if (w<=760) return Math.abs(menu.bottom-innerHeight)<1 && menu.top>=0 && menu.width<=w;
      const input=document.getElementById("composer").getBoundingClientRect();
      return menu.width<=240 && Math.abs(menu.x-input.x)<1 && Math.abs(menu.bottom+6-input.y)<1;
    },width);
    assert.ok(await dlg.evaluate(n=>n.scrollWidth<=n.clientWidth+1));
    if (height===205) {
      await dlg.locator("summary").scrollIntoViewIfNeeded();
      assert.ok(await dlg.evaluate(n=>n.scrollTop>0));
      await dlg.evaluate(n=>{n.scrollTop=0;});
    }
    assert.equal(await dlg.locator(".picker-grip").isVisible(),width<=760);
  }
  await dlg.locator(".picker-grip").click();
  assert.ok(await dlg.isHidden());
  assert.equal(await page.evaluate(()=>document.activeElement.id),"sources-open");
  assert.deepEqual(errors,[]);
});

test("prepare a real oversized camera bitmap locally, leave documents and original photos untouched",async t=>{
  const browser=await launch();t.after(()=>browser.close());
  const errors=[];
  const page=await isolatedPage(browser,errors,false);
  const result=await page.evaluate(async()=>{
    const api=window.RoundtableAttachments;
    const canvas=document.createElement("canvas");canvas.width=1800;canvas.height=1440;
    const ctx=canvas.getContext("2d");
    const frame=ctx.createImageData(canvas.width,canvas.height);
    let seed=7;
    for (let i=0;i<frame.data.length;i+=4) {
      seed=(Math.imul(seed,1664525)+1013904223)>>>0;
      frame.data[i]=seed>>>24;frame.data[i+1]=(seed>>>16)&255;frame.data[i+2]=(seed>>>8)&255;frame.data[i+3]=255;
    }
    ctx.putImageData(frame,0,0);
    const blob=await new Promise(r=>canvas.toBlob(r,"image/png"));
    const original=new File([blob],"相册截图.png",{type:"image/png"});
    const converted=await api.prepare(original,new AbortController().signal);
    const img=await createImageBitmap(converted);const dims=[img.width,img.height];img.close();
    const plain=new File(["测试"],"材料.txt",{type:"text/plain"});
    const doc=await api.prepare(plain);
    const ctl=new AbortController();ctl.abort();
    let cancelled=false;
    try { await api.prepare(original,ctl.signal); } catch(e) { cancelled=e.name==="AbortError"; }
    return {source:original.size,size:converted.size,type:converted.type,name:converted.name,
      dims,unchanged:plain===doc,cancelled,valid:!api.validate(converted,true)};
  });
  assert.ok(result.source>2097152 && result.size>0 && result.size<=2097152);
  assert.deepEqual(result.dims,[1800,1440]);
  assert.equal(result.type,"image/jpeg");assert.equal(result.name,"相册截图.jpg");
  assert.ok(result.unchanged && result.valid && result.cancelled);
  assert.deepEqual(errors,[]);
});

test("the paste control counts code points, keeps the tail and blocks oversized submissions",async t=>{
  const browser=await launch(); t.after(()=>browser.close());
  const errors=[], page=await isolatedPage(browser,errors,true);
  await page.locator("#sources-open").click();
  await page.locator("#source-paste-toggle").click();
  const input=page.locator("#source-paste-text");
  const long="🌱".repeat(11999)+"最后";
  await input.fill(long);
  assert.equal(await input.inputValue(),long);
  assert.match(await page.locator("#source-paste-limit").innerText(),/超过 1 字符/);
  await page.locator("#source-paste-save").click();
  assert.equal(await input.inputValue(),long);
  assert.equal(await input.getAttribute("aria-invalid"),"true");
  await input.fill("🌱".repeat(12000));
  assert.equal(await input.getAttribute("aria-invalid"),"false");
  await page.locator("#source-paste-toggle").click();
  await page.locator("#source-paste-toggle").click();
  assert.equal(Array.from(await input.inputValue()).length,12000);
  assert.deepEqual(errors,[]);
});

test("a slow photo can be cancelled while a later upload remains independent, with visible background errors",async t=>{
  const browser=await launch();t.after(()=>browser.close());
  const errors=[], page=await isolatedPage(browser,errors,true);
  const posts=[];
  page.on("request",r=>{ if(r.method()==="POST"&&!r.url().includes("/drafts")) posts.push(r.url()); });
  await page.evaluate(()=>{
    window.pendingDecode=[];
    window.createImageBitmap=()=>new Promise(resolve=>window.pendingDecode.push(resolve));
    window.completeDecode=()=>window.pendingDecode.shift()(document.createElement("canvas"));
  });
  const open=page.locator("#sources-open"), done=page.locator("#sources-done");
  await open.click();
  const load=async name=>{
    await page.locator("#source-album-input").setInputFiles({name,mimeType:"image/webp",buffer:Buffer.from("test")});
    await page.locator("#sources-status").filter({hasText:"正在本机处理"}).waitFor();
  };
  await load("第一张.webp");
  await done.click();
  await page.locator(".pending-source").click();
  await page.locator("#sources-cancel-request").click();
  assert.match(await page.locator("#sources-error").innerText(),/已取消.*未上传/);
  await load("第二张.webp");
  await page.evaluate(()=>window.completeDecode());
  assert.equal(await page.locator("#sources-error").isVisible(),false);
  assert.match(await page.locator("#sources-status").innerText(),/正在本机处理/);
  await done.click();
  await page.route("**/api/draft-sources/**",r=>r.fulfill({status:400,json:{error:"图片文字不清晰。"}}));
  await page.evaluate(()=>window.completeDecode());
  const problem=page.locator(".pending-source").filter({hasText:"点此查看"});
  await problem.waitFor();
  await problem.click();
  assert.match(await page.locator("#sources-error").innerText(),/第二张\.webp.*图片文字不清晰/);
  assert.equal(posts.length,1);
  assert.deepEqual(errors,[]);
});

test("long screenshots and compact JPEGs respect OCR bounds, huge headers stop before decode",async t=>{
  const browser=await launch();t.after(()=>browser.close());
  const errors=[], page=await isolatedPage(browser,errors,true);
  const data=await page.evaluate(async()=>{
    const canvas=document.createElement("canvas"), {prepare}=window.RoundtableAttachments;
    const convert=async(height,ext,type)=>{
      canvas.width=360; canvas.height=height;
      const ctx=canvas.getContext("2d");
      ctx.fillStyle="#fff";ctx.fillRect(0,0,360,height);
      ctx.fillStyle="#000";ctx.font="19px sans-serif";
      for(let y=26;y<height;y+=60)ctx.fillText("14:00–14:30   阅读 30 分钟",14,y);
      const blob=await new Promise(r=>canvas.toBlob(r,type,.86));
      const original=new File([blob],"长截图."+ext,{type});
      const result=await prepare(original);
      const photo=await createImageBitmap(result);
      const size=[photo.width,photo.height];photo.close();
      return {size,unchanged:original===result,bytes:original.size,output:result.size,type:result.type};
    };
    const valid=await convert(900,"jpg","image/jpeg");
    const png=await convert(10800,"png","image/png"),jpeg=await convert(10800,"jpg","image/jpeg");
    const header=new DataView(new ArrayBuffer(32));
    header.setUint32(0,0x89504e47);header.setUint32(12,0x49484452);
    header.setUint32(16,9000);header.setUint32(20,9000);
    const tooLarge=new File([header.buffer],"大图.png",{type:"image/png"});
    let decoded=false,message="";
    window.createImageBitmap=()=>{decoded=true;throw new Error("decoded");};
    try {await prepare(tooLarge);}catch(error){message=error.message;}
    return {valid,png,jpeg,decoded,message};
  });
  assert.equal(data.valid.unchanged,true);
  for(const [key,type] of [["png","image/png"],["jpeg","image/jpeg"]]){
    const photo=data[key];
    assert.ok(photo.bytes<=2097152 && photo.output<=2097152 && !photo.unchanged);
    assert.deepEqual(photo.size,[320,9600]);
    assert.equal(photo.type,type);
  }
  assert.match(data.message,/图片太大/);
  assert.equal(data.decoded,false);
  assert.deepEqual(errors,[]);
});
