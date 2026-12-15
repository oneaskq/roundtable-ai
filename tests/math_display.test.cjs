const {test} = require("node:test");
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const asset = name => fs.readFileSync(path.join(__dirname,"../static",name),"utf8");
const context = {window:{}};
const code = asset("message-math.js");
vm.runInNewContext(code,context);
const {token,block,supported}=context.window.RoundtableMath;

test("the local renderer has a matching integrity pin and only DOM nodes are used",()=>{
  const vendor=asset("temml-0141.js");
  const hash=crypto.createHash("sha384").update(vendor).digest("base64");
  assert.ok(code.includes('"sha384-'+hash+'"'));
  assert.match(asset("temml-LICENSE.md"),/Copyright \(c\) 2020 Ron Kok/);
  assert.doesNotMatch(code+vendor,/\b(?:innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval)\b/);
});

test("TeX delimiters preserve the exact source, including escaped dollars",()=>{
  for (const raw of ["\\(x^2 + y^2\\)", "\\[\\frac{a}{b}\\]", "$$x_{n+1}$$","$E=mc^2$","$\\text{\\$5}+x$","$|x|^2$","$|x|$","$x$"]) {
    const result=token("求"+raw+"。",1);
    assert.equal(result?.source,raw,raw);
    assert.equal(result.next,raw.length+1);
    assert.ok(supported(result.body),raw);
  }
  const lines=["第一步","\\[","\\begin{aligned}","x&=a+b\\\\","y&=a-b","\\end{aligned}","\\]","第二步"];
  const multi=block(lines,1);
  assert.equal(multi.after,7);
  assert.equal(multi.source,lines.slice(1,7).join("\n"));
  assert.ok(supported(multi.body));
  assert.equal(block(["$$","```text","$$"],0),null);
  assert.equal(block(["$$x$$ 和 $$y$$"],0),null);
});

test("prices, environment variables and unfinished expressions stay literal",()=>{
  for (const s of ["$42.00，原价 $60", "$10 – $20","$5.00$","$100$1","$PATH$","$HOME/bin",
    "$x = 4","$ a+b $","$x\nother$","$`x`$","$$","\\[example","$"+"x".repeat(1700)+"$"])
    assert.equal(token(s,0),null,s);
});

test("reject input beyond native math notation before loading the renderer",()=>{
  for (const body of ["\\href{url}{x}", "\\includegraphics{img}", "\\color{red}x", "\\class{x}{y}",
      "\\def\\m{a}\\m", "\\gdef\\x{1}", "\\htmlId{a}{b}", "\\begin{document}x\\end{document}",
      "}{", "{".repeat(28)+"a"+"}".repeat(28), "x".repeat(1700), "\\alpha".repeat(161), "a%comment", "x\u202e1"])
    assert.equal(supported(body),false,body.slice(0,60));
});
