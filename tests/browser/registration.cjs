const {test} = require("node:test");
const assert = require("node:assert/strict");
const {isolatedPage, launch, members} = require("./isolated.cjs");

test("signup keeps passwords separate, masks on leave, and never posts a mismatch", async t => {
  const browser=await launch(), errors=[], sent=[];
  t.after(()=>browser.close());
  const page=await isolatedPage(browser, errors, true, members, {guest:true});
  await page.setViewportSize({width:320,height:680});
  await page.locator("#guest-login").click();
  await page.route("**/api/auth/register", route=>{
    const payload=route.request().postDataJSON();
    sent.push(payload);
    return route.fulfill({status:409,json:{error:"此邮箱已注册。"}});
  });
  const first=page.locator("#auth-password"), second=page.locator("#auth-password-confirm");
  const submit=page.locator("#auth-submit");
  assert.equal(await second.isVisible(),false);
  assert.equal(await second.isDisabled(),true);
  assert.equal(await first.getAttribute("autocomplete"),"current-password");
  await page.locator("#tab-register").click();
  await page.locator("#auth-email").fill("example@example.test");
  for (const box of [first,second]) {
    assert.equal(await box.getAttribute("autocomplete"),"new-password");
    assert.equal(await box.getAttribute("type"),"password");
    assert.equal(await box.evaluate(el=>el.required),true);
  }
  const password=" Test-Pass-勿用-24 ";
  await first.fill(password);
  await page.getByRole("button",{name:"显示密码",exact:true}).tap();
  assert.equal(await first.getAttribute("type"),"text");
  assert.equal(await second.getAttribute("type"),"password");
  await submit.click();
  assert.equal(await second.evaluate(el=>el===document.activeElement),true);
  await second.fill(password.trim());
  await page.getByRole("button",{name:"显示确认密码"}).tap();
  assert.equal(await second.getAttribute("type"),"text");
  await page.getByRole("button",{name:"隐藏密码",exact:true}).tap();
  assert.equal(await first.inputValue(),password);
  assert.equal(await first.getAttribute("type"),"password");
  assert.equal(await second.getAttribute("type"),"text");
  await page.evaluate(()=>window.dispatchEvent(new Event("pagehide")));
  assert.equal(await second.getAttribute("type"),"password");
  await submit.click();
  const match=page.locator("#auth-password-match");
  assert.match(await match.innerText(),/不一致/);
  await second.fill(password);
  assert.equal(await second.getAttribute("aria-invalid"),"false");
  await first.fill(password+"x");
  await second.press("Enter");
  assert.match(await match.innerText(),/不一致/);
  assert.deepEqual(sent,[]);
  await first.fill(password);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
  await submit.click();
  await page.locator("#auth-error").waitFor();
  assert.deepEqual(sent,[{email:"example@example.test",password,display_name:""}]);
  await page.locator("#auth-password-toggle").click();
  await page.locator("#tab-login").click();
  assert.equal(await second.isDisabled(),true);
  for (const box of [first, second]) {
    assert.equal(await box.inputValue(),"");
    assert.equal(await box.getAttribute("type"),"password");
  }
  assert.equal(await page.locator("#auth-email").inputValue(),"example@example.test");
  assert.deepEqual(errors,[]);
});

test("password reset has independently keyboard-operated visibility and clears on return", async t => {
  const browser=await launch(), errors=[];
  t.after(()=>browser.close());
  const page=await isolatedPage(browser,errors,false,members,{guest:true});
  await page.evaluate(()=>{location.hash="reset_uid=demo&reset_token=test";});
  await page.locator("#recovery-confirm-form").waitFor();
  await page.locator("#recovery-password").fill("demo-reset-123");
  await page.locator("#recovery-password-toggle").press("Space");
  assert.equal(await page.locator("#recovery-password").getAttribute("type"),"text");
  assert.equal(await page.locator("#recovery-password-confirm").getAttribute("type"),"password");
  await page.locator("#auth-back").click();
  await page.locator("#auth-form").waitFor();
  assert.equal(await page.locator("#recovery-password").getAttribute("type"),"password");
  assert.equal(await page.locator("#recovery-password").inputValue(),"");
  assert.deepEqual(errors,[]);
});
